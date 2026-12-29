"""Review evidence normalization."""

from __future__ import annotations

import json
import re
from argparse import Namespace
from pathlib import Path
from typing import Any

import yaml

from .github_pr_state import collect_github_pr_state
from .role_models import requires_pullfrog_review
from .reporting import emit_report
from .self_review import validate_self_review_artifact
from .status import collect_status

REVIEW_EVIDENCE_FILE = ".speculoos/review-evidence.json"
READY_STATUSES = {"approved", "passed", "success"}
FAILED_STATUSES = {"blocked", "cancelled", "changes_requested", "error", "failed", "failure", "unauthorized"}
WAITING_STATUSES = {"missing", "pending", "pending-live-read", "skipped", "stale", "unavailable"}
ADVISORY_STATUSES = {"advisory", "warn-only", "warning"}
REVIEWER_POLICIES = {"required", "optional", "disabled"}
SHA_RE = re.compile(r"[0-9a-fA-F]{40}")


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _string_list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def _text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _positive_int(value: object) -> bool:
    try:
        return int(str(value).strip()) > 0
    except (TypeError, ValueError):
        return False


def _source_reviewed_head(source: dict[str, Any]) -> str:
    for key in ("reviewed_head_sha", "head_sha", "commit_sha", "commit_id"):
        value = _text(source.get(key)).lower()
        if value:
            return value
    return ""


def _with_expected_head_check(name: str, source: dict[str, Any], expected_head_sha: str | None) -> dict[str, Any]:
    expected = _text(expected_head_sha).lower()
    if not expected or not SHA_RE.fullmatch(expected):
        return source
    reviewed = _source_reviewed_head(source)
    if not reviewed or reviewed == expected:
        return source
    status = _text(source.get("status")).lower()
    if status not in READY_STATUSES:
        return source
    checked = dict(source)
    checked["status"] = "stale"
    checked["summary"] = f"{name} review evidence does not match the expected PR head."
    return checked


def _source_summary(key: str, source: dict[str, Any], required: bool, policy: str) -> dict[str, Any]:
    summary = {
        "name": key,
        "kind": str(source.get("kind", key)),
        "required": required,
        "policy": policy,
        "status": str(source.get("status", "missing")),
        "summary": str(source.get("summary", "")),
        "evidence_ref": str(source.get("evidence_ref", "")),
        "updated_at": str(source.get("updated_at", "")),
    }
    reviewed_head = _source_reviewed_head(source)
    if reviewed_head:
        summary["reviewed_head_sha"] = reviewed_head
    for key_name in (
        "schema_version",
        "provider",
        "model",
        "route",
        "cost_usd",
        "latency_ms",
        "finding_count",
        "blocking_finding_count",
        "blocking_findings_count",
        "false_positive_count",
        "input_tokens",
        "output_tokens",
        "total_tokens",
        "human_summary",
        "findings_count",
        "command_comment_url",
        "review_url",
        "check_run_url",
        "run_id",
    ):
        if key_name in source:
            summary[key_name] = str(source.get(key_name, ""))
    return summary


def _with_reviewer_specific_checks(name: str, source: dict[str, Any]) -> dict[str, Any]:
    kind = _text(source.get("kind") or name)
    if name != "mergeguez_review" and kind != "mergeguez_review":
        return source
    status = _text(source.get("status")).lower()
    blocking_count = source.get("blocking_finding_count", source.get("blocking_findings_count"))
    if status in READY_STATUSES and _positive_int(blocking_count):
        checked = dict(source)
        checked["status"] = "blocked"
        checked["summary"] = "Mergeguez review has unresolved blocking findings."
        return checked
    return source


def _reviewer_policies(requirements: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], list[str], list[str]]:
    reviewers = requirements.get("reviewers", {})
    warnings: list[str] = []
    blockers: list[str] = []
    policies: dict[str, dict[str, Any]] = {}

    if not isinstance(reviewers, dict):
        return policies, ["review evidence reviewers should be an object"], blockers

    for name, config in reviewers.items():
        key = str(name).strip()
        if not key:
            warnings.append("reviewer policy with empty name ignored")
            continue
        allow_skipped = False
        if isinstance(config, str):
            policy = config.strip().lower()
        elif isinstance(config, dict):
            policy = str(config.get("policy", config.get("mode", ""))).strip().lower()
            allow_skipped = bool(config.get("allow_skipped", False))
        else:
            policy = ""
        if policy not in REVIEWER_POLICIES:
            blockers.append(f"reviewer policy {key} must be one of: disabled, optional, required")
            continue
        policies[key] = {"policy": policy, "allow_skipped": allow_skipped}
    return policies, warnings, blockers


def _reviewer_groups(requirements: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], list[str], list[str]]:
    raw_groups = requirements.get("reviewer_groups", {})
    warnings: list[str] = []
    blockers: list[str] = []
    groups: dict[str, dict[str, Any]] = {}

    if not isinstance(raw_groups, dict):
        return groups, ["review evidence reviewer_groups should be an object"], blockers

    for name, config in raw_groups.items():
        key = str(name).strip()
        if not key:
            warnings.append("reviewer group with empty name ignored")
            continue
        if not isinstance(config, dict):
            blockers.append(f"reviewer group {key} must be an object")
            continue
        policy = str(config.get("policy", "required")).strip().lower()
        if policy not in REVIEWER_POLICIES:
            blockers.append(f"reviewer group {key} policy must be one of: disabled, optional, required")
            continue
        primary_members = _string_list(config.get("primary"))
        fallback_members = _string_list(config.get("fallback_any_of"))
        if not fallback_members:
            fallback_members = _string_list(config.get("emergency_fallback"))
        members = _string_list(config.get("any_of"))
        if not members:
            members = _string_list(config.get("reviewers"))
        if not members and primary_members:
            members = primary_members + fallback_members
        if not primary_members:
            primary_members = members
        if not members:
            blockers.append(f"reviewer group {key} must list at least one any_of reviewer")
            continue
        groups[key] = {
            "policy": policy,
            "any_of": members,
            "primary": primary_members,
            "fallback_any_of": fallback_members,
            "summary": str(config.get("summary", "")),
            "fallback_summary": str(config.get("fallback_summary", "")),
        }
    return groups, warnings, blockers


def collect_review_evidence(
    repo: str | Path = ".",
    status_overrides: dict[str, str | dict[str, Any]] | None = None,
    expected_head_sha: str | None = None,
    self_review_artifacts: list[str] | None = None,
) -> dict[str, Any]:
    root = Path(repo)
    path = root / REVIEW_EVIDENCE_FILE
    facts: dict[str, str] = {"review_evidence_file": REVIEW_EVIDENCE_FILE}
    warnings: list[str] = []
    blockers: list[str] = []
    checks: list[dict[str, str]] = []
    summaries: list[dict[str, Any]] = []
    summary_by_name: dict[str, dict[str, Any]] = {}
    group_summaries: list[dict[str, Any]] = []
    effective_overrides: dict[str, str | dict[str, Any]] = dict(status_overrides or {})

    if not path.exists():
        message = f"missing {REVIEW_EVIDENCE_FILE}"
        blockers.append(message)
        checks.append(_check("review_evidence_file", "blocked", message))
        facts.update(
            {
                "review_evidence_status": "blocked",
                "review_evidence_required_count": "0",
                "review_evidence_optional_count": "0",
            }
        )
        return {
            "status": "blocked",
            "facts": facts,
            "warnings": warnings,
            "blockers": blockers,
            "checks": checks,
            "sources": summaries,
            "reviewer_groups": group_summaries,
        }

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        message = f"invalid {REVIEW_EVIDENCE_FILE}: {exc}"
        blockers.append(message)
        checks.append(_check("review_evidence_file", "blocked", message))
        data = {}

    if not isinstance(data, dict):
        message = f"{REVIEW_EVIDENCE_FILE} must contain an object"
        blockers.append(message)
        checks.append(_check("review_evidence_file", "blocked", message))
        data = {}
    elif not blockers:
        checks.append(_check("review_evidence_file", "passed", REVIEW_EVIDENCE_FILE))

    for artifact in self_review_artifacts or []:
        validation = validate_self_review_artifact(artifact, expected_head_sha)
        facts.update(validation["facts"])
        warnings.extend(validation["warnings"])
        blockers.extend(validation["blockers"])
        checks.extend(validation["checks"])
        if validation["source"]:
            effective_overrides["self_managed"] = validation["source"]

    requirements = data.get("requirements", {})
    if not isinstance(requirements, dict):
        requirements = {}
        warnings.append("review evidence requirements should be an object")
    required_sources = _string_list(requirements.get("required_sources"))
    optional_sources = _string_list(requirements.get("optional_sources"))
    reviewer_policies, policy_warnings, policy_blockers = _reviewer_policies(requirements)
    reviewer_groups, group_warnings, group_blockers = _reviewer_groups(requirements)
    warnings.extend(policy_warnings)
    warnings.extend(group_warnings)
    blockers.extend(policy_blockers)
    blockers.extend(group_blockers)

    try:
        pullfrog_required = requires_pullfrog_review(root)
    except (OSError, ValueError, yaml.YAMLError):
        blockers.append("cannot establish review policy from the repository manifest")
        pullfrog_required = False
    if (pullfrog_required or reviewer_policies.get("pullfrog_review", {}).get("policy") == "required"
            or "pullfrog_review" in reviewer_groups.get("required_pr_review", {}).get("primary", [])):
        # Local status strings, retired broker evidence and even a previously
        # observed gate cannot attest current thread freshness at merge time.
        facts["required_review_backend"] = "pullfrog_review"
        reviewer_policies.update({
            "pullfrog_review": {"policy": "required", "allow_skipped": False},
            "self_managed": {"policy": "disabled"},
            "mergeguez_review": {"policy": "disabled"},
        })
        reviewer_groups["required_pr_review"] = {
            "policy": "required", "primary": ["pullfrog_review"],
            "any_of": ["pullfrog_review"], "fallback_any_of": [],
        }
        effective_overrides["pullfrog_review"] = {
            "kind": "pullfrog_review", "status": "pending-live-read",
            "summary": "Merge requires fresh Pullfrog base, head and thread verification.",
        }

    disabled_reviewers = {
        name for name, config in reviewer_policies.items() if config.get("policy") == "disabled"
    }
    for name, config in reviewer_policies.items():
        policy = str(config.get("policy"))
        if policy == "required" and name not in required_sources:
            required_sources.append(name)
        elif policy == "optional" and name not in optional_sources:
            optional_sources.append(name)

    sources = data.get("sources", {})
    if not isinstance(sources, dict):
        sources = {}
        blockers.append("review evidence sources must be an object")

    required_set = set(required_sources)
    disabled_set = set(disabled_reviewers)
    source_names = list(dict.fromkeys(required_sources + optional_sources + sorted(disabled_set) + sorted(sources.keys())))

    for name in source_names:
        policy = reviewer_policies.get(name, {}).get("policy")
        if not isinstance(policy, str):
            policy = "required" if name in required_set else "optional"
        if policy == "disabled":
            source = sources.get(name)
            source_for_summary = dict(source) if isinstance(source, dict) else {"kind": name}
            source_for_summary["status"] = "disabled"
            source_for_summary.setdefault("summary", f"{name} review gate is disabled")
            summaries.append(_source_summary(name, source_for_summary, False, policy))
            checks.append(_check(f"review_evidence:{name}", "passed", "disabled"))
            continue

        source = sources.get(name)
        required = name in required_set
        if not isinstance(source, dict) and name in effective_overrides:
            source = {"kind": name}
        if not isinstance(source, dict):
            detail = f"missing source {name}" if source is None else f"source {name} must be an object"
            if required:
                blockers.append(f"missing required review evidence source: {name}")
                checks.append(_check(f"review_evidence:{name}", "blocked", detail))
            else:
                warnings.append(f"optional review evidence source not recorded: {name}")
                checks.append(_check(f"review_evidence:{name}", "warning", detail))
            continue

        source_for_summary = dict(source)
        if name in effective_overrides:
            override = effective_overrides[name]
            if isinstance(override, dict):
                source_for_summary.update(override)
            else:
                source_for_summary["status"] = override
        source_for_summary = _with_expected_head_check(name, source_for_summary, expected_head_sha)
        source_for_summary = _with_reviewer_specific_checks(name, source_for_summary)
        status = str(source_for_summary.get("status", "missing")).strip().lower()
        allow_skipped = bool(reviewer_policies.get(name, {}).get("allow_skipped", False))
        summary = _source_summary(name, source_for_summary, required, policy)
        summaries.append(summary)
        summary_by_name[name] = summary
        if required and status == "skipped" and allow_skipped:
            checks.append(_check(f"review_evidence:{name}", "passed", summary["summary"] or status))
            warnings.append(f"required review evidence source {name} was explicitly allowed to skip")
        elif required and status not in READY_STATUSES:
            blockers.append(f"required review evidence source {name} is {status}")
            checks.append(_check(f"review_evidence:{name}", "blocked", summary["summary"] or status))
        elif status in ADVISORY_STATUSES:
            warnings.append(f"optional review evidence source {name} is {status}")
            checks.append(_check(f"review_evidence:{name}", "warning", summary["summary"] or status))
        elif status in FAILED_STATUSES or status in WAITING_STATUSES:
            warnings.append(f"optional review evidence source {name} is {status}")
            checks.append(_check(f"review_evidence:{name}", "warning", summary["summary"] or status))
        elif required:
            checks.append(_check(f"review_evidence:{name}", "passed", summary["summary"] or status))
        else:
            checks.append(_check(f"review_evidence:{name}", "passed", summary["summary"] or status))

    required_group_count = 0
    for group_name, config in reviewer_groups.items():
        policy = str(config.get("policy"))
        members = list(config.get("any_of", []))
        primary_members = list(config.get("primary", members))
        fallback_members = list(config.get("fallback_any_of", []))
        member_statuses = {
            member: str(summary_by_name.get(member, {}).get("status", "missing")).strip().lower()
            for member in members
        }
        ready_members = [member for member, status in member_statuses.items() if status in READY_STATUSES]
        primary_ready = [member for member in primary_members if member_statuses.get(member) in READY_STATUSES]
        fallback_ready = [member for member in fallback_members if member_statuses.get(member) in READY_STATUSES]
        used_fallback = bool(fallback_ready and not primary_ready)
        group_summary = {
            "name": group_name,
            "policy": policy,
            "required": policy == "required",
            "any_of": members,
            "primary": primary_members,
            "fallback_any_of": fallback_members,
            "ready_sources": ready_members,
            "primary_ready_sources": primary_ready,
            "fallback_ready_sources": fallback_ready,
            "used_fallback": used_fallback,
            "member_statuses": member_statuses,
            "summary": str(config.get("summary", "")),
            "fallback_summary": str(config.get("fallback_summary", "")),
        }
        group_summaries.append(group_summary)
        if policy == "disabled":
            checks.append(_check(f"reviewer_group:{group_name}", "passed", "disabled"))
            continue
        if policy == "required":
            required_group_count += 1
        if ready_members:
            if used_fallback:
                fallback_detail = ", ".join(fallback_ready)
                warnings.append(f"reviewer group {group_name} used emergency fallback: {fallback_detail}")
                checks.append(_check(f"reviewer_group:{group_name}", "warning", fallback_detail))
            else:
                checks.append(_check(f"reviewer_group:{group_name}", "passed", ", ".join(ready_members)))
            continue
        status_detail = ", ".join(f"{member}={status}" for member, status in member_statuses.items())
        detail = status_detail or "no reviewer evidence sources"
        if policy == "required":
            blockers.append(f"required reviewer group {group_name} has no ready source: {detail}")
            checks.append(_check(f"reviewer_group:{group_name}", "blocked", detail))
        else:
            warnings.append(f"optional reviewer group {group_name} has no ready source: {detail}")
            checks.append(_check(f"reviewer_group:{group_name}", "warning", detail))

    if not required_sources and required_group_count == 0:
        warnings.append("review evidence has no required_sources")
    facts.update(
        {
            "review_evidence_status": "blocked" if blockers else "ready",
            "review_evidence_required_count": str(len(required_sources)),
            "review_evidence_optional_count": str(len(optional_sources)),
            "review_evidence_disabled_count": str(len(disabled_set)),
            "review_evidence_source_count": str(len(summaries)),
            "reviewer_group_count": str(len(group_summaries)),
            "reviewer_group_required_count": str(required_group_count),
        }
    )
    for name, config in sorted(reviewer_policies.items()):
        facts[f"reviewer_policy_{name}"] = str(config.get("policy"))
    for group in group_summaries:
        if group.get("used_fallback"):
            facts[f"reviewer_group_{group['name']}"] = "fallback"
        else:
            facts[f"reviewer_group_{group['name']}"] = "ready" if group["ready_sources"] else "blocked"
    return {
        "status": "blocked" if blockers else "ready",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
        "sources": summaries,
        "reviewer_groups": group_summaries,
    }


def review_evidence_command(args: Namespace) -> int:
    status = collect_status(args.repo, args.base, args.repo_slug)
    live_state = collect_github_pr_state(
        args,
        getattr(args, "pr", None),
        getattr(args, "expected_head_sha", None),
        getattr(args, "expected_base", None) or args.base,
    )
    evidence = collect_review_evidence(
        status["repo"],
        status_overrides=live_state["review_evidence_overrides"],
        expected_head_sha=getattr(args, "expected_head_sha", None),
        self_review_artifacts=getattr(args, "self_review_artifact", None),
    )
    facts = dict(status["facts"])
    facts.update(live_state["facts"])
    facts.update(evidence["facts"])
    blockers = list(status["blockers"]) + live_state["blockers"] + evidence["blockers"]
    report = {
        "command": "review-evidence",
        "repo": status["repo"],
        "repo_slug": args.repo_slug,
        "status": "blocked" if blockers else evidence["status"],
        "facts": facts,
        "warnings": list(status["warnings"]) + live_state["warnings"] + evidence["warnings"],
        "blockers": blockers,
        "checks": list(status["checks"]) + live_state["checks"] + evidence["checks"],
        "sources": evidence["sources"],
        "reviewer_groups": evidence["reviewer_groups"],
        "live_pr_state": live_state["state"],
    }
    emit_report(report, args.json)
    return 1 if report["blockers"] else 0
