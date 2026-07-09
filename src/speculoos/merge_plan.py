"""Dry-run merge planning."""

from __future__ import annotations

import re
from argparse import Namespace
from pathlib import Path
from typing import Any

from .actors import ACTORS_FILE, load_actor_profiles, select_branch_policy
from .github_pr_state import collect_github_pr_state
from .reporting import emit_report
from .review_evidence import collect_review_evidence
from .status import collect_status

MERGE_ACTOR_ROLE = "merge_actor"
SHA_RE = re.compile(r"[0-9a-fA-F]{40}")
REQUIRED_REVIEWER_NAMES = {"mergeguez_review", "pullfrog"}
AUTO_MERGE_HARD_DENY_BASE_REFS = {"main", "master"}
AUTO_MERGE_USER_LANE_ACTORS = {"user_api", "human_web"}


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
            if name == "mergeguez_review" and name not in reviewers:
                reviewers.append(name)
    return reviewers


def _primary_reviewer_group_gate(reviewer_groups: list[dict[str, Any]]) -> tuple[list[str], list[dict[str, str]]]:
    blockers: list[str] = []
    checks: list[dict[str, str]] = []
    for group in reviewer_groups:
        if not group.get("required"):
            continue
        primary = group.get("primary", [])
        if not isinstance(primary, list) or "mergeguez_review" not in primary:
            continue
        group_name = str(group.get("name", "unknown"))
        primary_ready = group.get("primary_ready_sources", [])
        if isinstance(primary_ready, list) and "mergeguez_review" in primary_ready:
            checks.append(_check(f"reviewer_group_primary:{group_name}", "passed", "mergeguez_review"))
            continue
        member_statuses = group.get("member_statuses", {})
        if not isinstance(member_statuses, dict):
            member_statuses = {}
        mergeguez_status = str(member_statuses.get("mergeguez_review", "missing")).strip().lower()
        detail = f"mergeguez_review={mergeguez_status or 'missing'}"
        fallback_ready = group.get("fallback_ready_sources", [])
        if isinstance(fallback_ready, list) and fallback_ready:
            detail = f"{detail}; fallback_ready={','.join(str(item) for item in fallback_ready)}"
        blockers.append(
            f"required reviewer group {group_name} needs primary mergeguez_review evidence before merge: {detail}"
        )
        checks.append(_check(f"reviewer_group_primary:{group_name}", "blocked", detail))
    return blockers, checks


def _bool_value(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    return default


def _int_value(value: Any) -> int | None:
    try:
        text = str(value).strip()
        if not text:
            return None
        return int(text)
    except (TypeError, ValueError):
        return None


def _auto_merge_config(branch_policy: dict[str, Any] | None) -> tuple[dict[str, Any], list[str]]:
    errors: list[str] = []
    if not branch_policy:
        return {"enabled": False, "delete_branch": False, "actor": ""}, errors
    raw = branch_policy.get("auto_merge")
    if raw is None:
        return {"enabled": False, "delete_branch": False, "actor": str(branch_policy.get("merge_actor", ""))}, errors
    if isinstance(raw, bool):
        return {
            "enabled": raw,
            "delete_branch": False,
            "actor": str(branch_policy.get("merge_actor", "")),
        }, errors
    if not isinstance(raw, dict):
        errors.append("branch policy auto_merge must be an object or boolean")
        return {"enabled": False, "delete_branch": False, "actor": str(branch_policy.get("merge_actor", ""))}, errors
    return {
        "enabled": _bool_value(raw.get("enabled"), False),
        "delete_branch": _bool_value(raw.get("delete_branch"), False),
        "actor": str(raw.get("actor") or branch_policy.get("merge_actor", "")),
    }, errors


def _release_like_base(ref: str) -> bool:
    return ref in AUTO_MERGE_HARD_DENY_BASE_REFS or ref.startswith("release/")


def _source_named(sources: list[dict[str, Any]], name: str) -> dict[str, Any]:
    for source in sources:
        if str(source.get("name", "")).strip() == name:
            return source
    return {}


def _blocking_finding_count(source: dict[str, Any]) -> int | None:
    if "blocking_findings_count" in source:
        return _int_value(source.get("blocking_findings_count"))
    return _int_value(source.get("blocking_finding_count"))


def _live_reviews(live_state: dict[str, Any]) -> list[dict[str, Any]]:
    reviews = live_state.get("reviews")
    if isinstance(reviews, list):
        return [item for item in reviews if isinstance(item, dict)]
    if isinstance(reviews, dict):
        raw_items = reviews.get("pull_request_reviews", reviews.get("items", []))
        if isinstance(raw_items, list):
            return [item for item in raw_items if isinstance(item, dict)]
    return []


def _review_login(review: dict[str, Any]) -> str:
    user = review.get("user")
    if isinstance(user, dict):
        return str(user.get("login", "")).strip()
    return str(review.get("user_login", "")).strip()


def _matches_review_actor(review: dict[str, Any], actor_name: str, actor_profile: dict[str, Any]) -> bool:
    login = _review_login(review).lower()
    bot_login = str(actor_profile.get("bot_login", "")).strip().lower()
    if bot_login and login == bot_login:
        return True
    actor_label = actor_name.replace("_", "").lower()
    return bool(actor_label and actor_label in login.replace("_", ""))


def _native_review_gate(
    *,
    live_state: dict[str, Any],
    expected_head_sha: str | None,
    review_actor_name: str,
    review_actor_profile: dict[str, Any],
) -> tuple[list[str], list[dict[str, str]]]:
    blockers: list[str] = []
    checks: list[dict[str, str]] = []
    reviews = _live_reviews(live_state)
    if not reviews:
        blockers.append("auto_merge needs native Mergeguez APPROVED review for the exact head")
        checks.append(_check("auto_merge_native_review", "blocked", "missing"))
        return blockers, checks

    expected = (expected_head_sha or "").lower()
    latest_actor_approval_index: int | None = None
    later_request_changes: list[str] = []
    for index, review in enumerate(reviews):
        state = str(review.get("state", "")).strip().upper()
        commit_id = str(review.get("commit_id", "")).strip().lower()
        if expected and commit_id and commit_id != expected:
            continue
        if _matches_review_actor(review, review_actor_name, review_actor_profile) and state == "APPROVED":
            latest_actor_approval_index = index

    if latest_actor_approval_index is None:
        blockers.append("auto_merge needs native Mergeguez APPROVED review for the exact head")
        checks.append(_check("auto_merge_native_review", "blocked", "missing APPROVED"))
        return blockers, checks

    for index, review in enumerate(reviews):
        if index <= latest_actor_approval_index:
            continue
        state = str(review.get("state", "")).strip().upper()
        commit_id = str(review.get("commit_id", "")).strip().lower()
        if expected and commit_id and commit_id != expected:
            continue
        if state in {"CHANGES_REQUESTED", "REQUEST_CHANGES"}:
            later_request_changes.append(_review_login(review) or "unknown reviewer")

    if later_request_changes:
        reviewers = ", ".join(later_request_changes)
        blockers.append(f"auto_merge blocked by later REQUEST_CHANGES review: {reviewers}")
        checks.append(_check("auto_merge_native_review", "blocked", f"later REQUEST_CHANGES: {reviewers}"))
    else:
        checks.append(_check("auto_merge_native_review", "passed", "native APPROVED with no later REQUEST_CHANGES"))
    return blockers, checks


def _auto_merge_report(
    *,
    branch_policy: dict[str, Any] | None,
    profiles: dict[str, Any],
    expected_base: str,
    expected_head_sha: str | None,
    live_state: dict[str, Any],
    evidence: dict[str, Any],
) -> dict[str, Any]:
    config, config_errors = _auto_merge_config(branch_policy)
    policy_name = str(branch_policy.get("name", "")) if branch_policy else "none"
    actor_name = str(config.get("actor", "")).strip()
    checks: list[dict[str, str]] = []
    blockers: list[str] = list(config_errors)
    enabled = bool(config.get("enabled"))
    delete_branch = bool(config.get("delete_branch"))
    status = "blocked" if blockers else "disabled"

    if not enabled:
        if not blockers:
            checks.append(_check("auto_merge_enabled", "passed", "disabled by policy"))
        return {
            "policy": policy_name,
            "enabled": False,
            "eligible": False,
            "status": status,
            "actor": actor_name,
            "delete_branch": delete_branch,
            "blockers": blockers or ["auto_merge disabled by policy"],
            "checks": checks,
        }

    checks.append(_check("auto_merge_enabled", "passed", "enabled by branch policy"))
    status = "blocked"

    if _release_like_base(expected_base):
        blockers.append(f"auto_merge is hard-denied for target branch {expected_base}")
        checks.append(_check("auto_merge_target_branch", "blocked", expected_base))
    else:
        checks.append(_check("auto_merge_target_branch", "passed", expected_base))

    if delete_branch:
        checks.append(_check("auto_merge_branch_deletion", "warning", "delete_branch requested separately"))
    else:
        checks.append(_check("auto_merge_branch_deletion", "passed", "delete_branch=false"))

    actor_profile = profiles.get(actor_name)
    if not actor_name:
        blockers.append("auto_merge needs a merge actor")
        checks.append(_check("auto_merge_actor", "blocked", "missing"))
        actor_profile = {}
    elif actor_name in AUTO_MERGE_USER_LANE_ACTORS:
        blockers.append(f"auto_merge actor must not use the user/manual promotion lane: {actor_name}")
        checks.append(_check("auto_merge_actor", "blocked", actor_name))
        actor_profile = actor_profile if isinstance(actor_profile, dict) else {}
    elif not isinstance(actor_profile, dict):
        blockers.append(f"unknown auto_merge actor profile: {actor_name}")
        checks.append(_check("auto_merge_actor", "blocked", actor_name))
        actor_profile = {}
    elif MERGE_ACTOR_ROLE not in actor_profile.get("roles", []):
        blockers.append(f"auto_merge actor profile {actor_name} does not support {MERGE_ACTOR_ROLE}")
        checks.append(_check("auto_merge_actor", "blocked", actor_name))
    else:
        checks.append(_check("auto_merge_actor", "passed", actor_name))

    live_facts = live_state.get("facts", {}) if isinstance(live_state.get("facts"), dict) else {}
    if live_facts.get("live_pr_state") != "read":
        blockers.append("auto_merge needs --live-check PR state")
        checks.append(_check("auto_merge_live_pr_state", "blocked", str(live_facts.get("live_pr_state", "missing"))))
    elif live_state.get("status") != "ok":
        blockers.append("auto_merge needs clean exact-head live PR state")
        checks.append(_check("auto_merge_live_pr_state", "blocked", "live PR blockers present"))
    else:
        checks.append(_check("auto_merge_live_pr_state", "passed", "exact-head live PR state is clean"))

    if live_facts.get("live_pr_checks") != "ready":
        blockers.append("auto_merge needs ready live PR checks")
        checks.append(_check("auto_merge_required_checks", "blocked", str(live_facts.get("live_pr_checks", "missing"))))
    else:
        checks.append(_check("auto_merge_required_checks", "passed", "ready"))

    if evidence["facts"].get("review_evidence_status") != "ready":
        blockers.append("auto_merge needs ready review evidence")
        checks.append(
            _check("auto_merge_review_evidence", "blocked", str(evidence["facts"].get("review_evidence_status")))
        )
    else:
        checks.append(_check("auto_merge_review_evidence", "passed", "ready"))

    mergeguez_source = _source_named(evidence["sources"], "mergeguez_review")
    blocking_count = _blocking_finding_count(mergeguez_source)
    if not mergeguez_source:
        blockers.append("auto_merge needs Mergeguez review evidence")
        checks.append(_check("auto_merge_blocking_findings", "blocked", "missing mergeguez_review"))
    elif blocking_count is None:
        blockers.append("auto_merge needs explicit Mergeguez blocking finding count")
        checks.append(_check("auto_merge_blocking_findings", "blocked", "missing count"))
    elif blocking_count != 0:
        blockers.append(f"auto_merge blocked by Mergeguez blocking findings: {blocking_count}")
        checks.append(_check("auto_merge_blocking_findings", "blocked", str(blocking_count)))
    else:
        checks.append(_check("auto_merge_blocking_findings", "passed", "0"))

    review_actor_name = str(branch_policy.get("review_actor", "")) if branch_policy else ""
    review_actor_profile = profiles.get(review_actor_name)
    if not isinstance(review_actor_profile, dict):
        review_actor_profile = {}
    native_blockers, native_checks = _native_review_gate(
        live_state=live_state.get("state", {}) if isinstance(live_state.get("state"), dict) else {},
        expected_head_sha=expected_head_sha,
        review_actor_name=review_actor_name,
        review_actor_profile=review_actor_profile,
    )
    blockers.extend(native_blockers)
    checks.extend(native_checks)

    eligible = not blockers
    return {
        "policy": policy_name,
        "enabled": True,
        "eligible": eligible,
        "status": "eligible" if eligible else "blocked",
        "actor": actor_name,
        "delete_branch": delete_branch,
        "blockers": blockers,
        "checks": checks,
    }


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
    auto_merge = _auto_merge_report(
        branch_policy=branch_policy,
        profiles=profiles,
        expected_base=expected_base,
        expected_head_sha=expected_head_sha,
        live_state=live_state,
        evidence=evidence,
    )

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

    planned_actions = [
        "read live PR state through the approved broker path",
        "verify PR number, base branch, head branch when supplied, and exact head SHA",
        "verify normalized reviewer, checks, and local validation evidence",
        f"ask for explicit approval naming PR #{pr_number or 'unknown'} and the expected head SHA",
        "resolve private actor credentials only after a future auth setup is approved",
        f"execute the GitHub merge API with method {args.merge_method} in a future write command",
        "verify GitHub reports the expected merge actor and record sanitized evidence",
    ]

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
        "live_pr_state": live_state["state"],
        "planned_actions": planned_actions,
    }
    return report


def merge_plan_command(args: Namespace) -> int:
    report = collect_merge_plan(args)
    emit_report(report, args.json)
    return 1 if report["blockers"] else 0
