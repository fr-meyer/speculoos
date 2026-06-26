"""Review evidence normalization."""

from __future__ import annotations

import json
from argparse import Namespace
from pathlib import Path
from typing import Any

from .github_pr_state import collect_github_pr_state
from .reporting import emit_report
from .status import collect_status

REVIEW_EVIDENCE_FILE = ".speculoos/review-evidence.json"
READY_STATUSES = {"approved", "passed", "success"}
FAILED_STATUSES = {"blocked", "error", "failed", "failure"}
WAITING_STATUSES = {"missing", "pending", "pending-live-read", "skipped", "stale", "unavailable"}
ADVISORY_STATUSES = {"advisory", "warn-only", "warning"}
REVIEWER_POLICIES = {"required", "optional", "disabled"}


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _string_list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def _source_summary(key: str, source: dict[str, Any], required: bool, policy: str) -> dict[str, Any]:
    return {
        "name": key,
        "kind": str(source.get("kind", key)),
        "required": required,
        "policy": policy,
        "status": str(source.get("status", "missing")),
        "summary": str(source.get("summary", "")),
        "evidence_ref": str(source.get("evidence_ref", "")),
        "updated_at": str(source.get("updated_at", "")),
    }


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


def collect_review_evidence(
    repo: str | Path = ".",
    status_overrides: dict[str, str | dict[str, Any]] | None = None,
) -> dict[str, Any]:
    root = Path(repo)
    path = root / REVIEW_EVIDENCE_FILE
    facts: dict[str, str] = {"review_evidence_file": REVIEW_EVIDENCE_FILE}
    warnings: list[str] = []
    blockers: list[str] = []
    checks: list[dict[str, str]] = []
    summaries: list[dict[str, Any]] = []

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

    requirements = data.get("requirements", {})
    if not isinstance(requirements, dict):
        requirements = {}
        warnings.append("review evidence requirements should be an object")
    required_sources = _string_list(requirements.get("required_sources"))
    optional_sources = _string_list(requirements.get("optional_sources"))
    reviewer_policies, policy_warnings, policy_blockers = _reviewer_policies(requirements)
    warnings.extend(policy_warnings)
    blockers.extend(policy_blockers)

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
        if status_overrides and name in status_overrides:
            override = status_overrides[name]
            if isinstance(override, dict):
                source_for_summary.update(override)
            else:
                source_for_summary["status"] = override
        status = str(source_for_summary.get("status", "missing")).strip().lower()
        allow_skipped = bool(reviewer_policies.get(name, {}).get("allow_skipped", False))
        summary = _source_summary(name, source_for_summary, required, policy)
        summaries.append(summary)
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

    if not required_sources:
        warnings.append("review evidence has no required_sources")
    facts.update(
        {
            "review_evidence_status": "blocked" if blockers else "ready",
            "review_evidence_required_count": str(len(required_sources)),
            "review_evidence_optional_count": str(len(optional_sources)),
            "review_evidence_disabled_count": str(len(disabled_set)),
            "review_evidence_source_count": str(len(summaries)),
        }
    )
    for name, config in sorted(reviewer_policies.items()):
        facts[f"reviewer_policy_{name}"] = str(config.get("policy"))
    return {
        "status": "blocked" if blockers else "ready",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
        "sources": summaries,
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
        "live_pr_state": live_state["state"],
    }
    emit_report(report, args.json)
    return 1 if report["blockers"] else 0
