"""Live read-only GitHub PR state checks through a broker."""

from __future__ import annotations

import json
import subprocess
from argparse import Namespace
from pathlib import Path
from typing import Any


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _broker_repo_alias(args: Namespace) -> str:
    explicit = getattr(args, "broker_repo", None)
    if explicit:
        return str(explicit)
    repo_slug = getattr(args, "repo_slug", None)
    if repo_slug and "/" in str(repo_slug):
        return str(repo_slug).rsplit("/", 1)[1].lower()
    repo = getattr(args, "repo", ".")
    return Path(str(repo)).resolve().name.lower()


def _safe_text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _run_broker(args: Namespace, pr_number: str) -> tuple[dict[str, Any] | None, str | None]:
    broker = getattr(args, "broker_command", None) or "mergeguez"
    command = [broker, "pr-state", _broker_repo_alias(args), pr_number]
    if getattr(args, "broker_with_project_token", False):
        command.append("--with-project-token")
    command.append("--json")
    try:
        result = subprocess.run(command, check=False, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    except OSError as exc:
        return None, f"broker pr-state failed to start: {exc}"
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        return None, f"broker pr-state failed: {detail[:500]}"
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        return None, f"broker pr-state returned invalid JSON: {exc}"
    if not isinstance(payload, dict):
        return None, "broker pr-state JSON must be an object"
    return payload, None


def collect_github_pr_state(
    args: Namespace,
    pr_number: str | None,
    expected_head_sha: str | None,
    expected_base: str,
) -> dict[str, Any]:
    if not getattr(args, "live_check", False):
        return {
            "status": "not-read",
            "facts": {"live_pr_state": "not-read-yet"},
            "warnings": [],
            "blockers": [],
            "checks": [],
            "state": {},
            "review_evidence_overrides": {},
        }

    facts: dict[str, str] = {"live_pr_state": "requested"}
    warnings: list[str] = []
    blockers: list[str] = []
    checks: list[dict[str, str]] = []
    if not pr_number:
        blockers.append("live PR state check needs a valid --pr")
    if not expected_head_sha:
        blockers.append("live PR state check needs a valid --expected-head-sha")
    if blockers:
        return {
            "status": "blocked",
            "facts": facts,
            "warnings": warnings,
            "blockers": blockers,
            "checks": [_check("live_pr_state", "blocked", "missing required live check inputs")],
            "state": {},
            "review_evidence_overrides": {},
        }

    payload, error = _run_broker(args, pr_number)
    if error:
        blockers.append(error)
        return {
            "status": "blocked",
            "facts": facts,
            "warnings": warnings,
            "blockers": blockers,
            "checks": [_check("live_pr_state", "blocked", error)],
            "state": {},
            "review_evidence_overrides": {},
        }

    number = str(payload.get("number"))
    base = payload.get("base") if isinstance(payload.get("base"), dict) else {}
    head = payload.get("head") if isinstance(payload.get("head"), dict) else {}
    checks_payload = payload.get("checks") if isinstance(payload.get("checks"), dict) else {}
    base_ref = _safe_text(base.get("ref"))
    head_ref = _safe_text(head.get("ref"))
    head_sha = _safe_text(head.get("sha")).lower()
    expected_head_branch = _safe_text(getattr(args, "expected_head_branch", None))
    checks_ready = checks_payload.get("ready") is True
    mergeable = payload.get("mergeable")
    mergeable_state = _safe_text(payload.get("mergeable_state"))

    facts.update(
        {
            "live_pr_state": "read",
            "live_pr_url": _safe_text(payload.get("html_url")),
            "live_pr_number": number,
            "live_pr_base_branch": base_ref,
            "live_pr_head_branch": head_ref,
            "live_pr_head_sha": head_sha,
            "live_pr_mergeable": str(mergeable).lower(),
            "live_pr_mergeable_state": mergeable_state or "unknown",
            "live_pr_checks": "ready" if checks_ready else "blocked",
            "live_pr_token_mode": _safe_text(payload.get("token_permission_mode")),
        }
    )

    if number != pr_number:
        blockers.append(f"live PR number mismatch: expected {pr_number}, got {number}")
        checks.append(_check("live_pr_number", "blocked", number))
    else:
        checks.append(_check("live_pr_number", "passed", f"PR #{number}"))

    if payload.get("state") != "open":
        blockers.append(f"live PR is not open: {payload.get('state')}")
        checks.append(_check("live_pr_open", "blocked", _safe_text(payload.get("state"))))
    else:
        checks.append(_check("live_pr_open", "passed", "open"))

    if payload.get("draft") is True:
        blockers.append("live PR is draft")
        checks.append(_check("live_pr_draft", "blocked", "draft"))
    else:
        checks.append(_check("live_pr_draft", "passed", "not draft"))

    if base_ref != expected_base:
        blockers.append(f"live PR base mismatch: expected {expected_base}, got {base_ref or 'unknown'}")
        checks.append(_check("live_pr_base_branch", "blocked", base_ref or "unknown"))
    else:
        checks.append(_check("live_pr_base_branch", "passed", base_ref))

    if expected_head_branch and head_ref != expected_head_branch:
        blockers.append(f"live PR head branch mismatch: expected {expected_head_branch}, got {head_ref or 'unknown'}")
        checks.append(_check("live_pr_head_branch", "blocked", head_ref or "unknown"))
    elif expected_head_branch:
        checks.append(_check("live_pr_head_branch", "passed", head_ref))
    else:
        warnings.append("no --expected-head-branch supplied for live PR state check")
        checks.append(_check("live_pr_head_branch", "warning", head_ref or "not supplied"))

    if head_sha != expected_head_sha:
        blockers.append(f"live PR head SHA mismatch: expected {expected_head_sha}, got {head_sha or 'unknown'}")
        checks.append(_check("live_pr_head_sha", "blocked", head_sha or "unknown"))
    else:
        checks.append(_check("live_pr_head_sha", "passed", head_sha))

    if mergeable is not True:
        blockers.append(f"live PR mergeability is not confirmed: {mergeable_state or mergeable}")
        checks.append(_check("live_pr_mergeability", "blocked", mergeable_state or str(mergeable)))
    else:
        checks.append(_check("live_pr_mergeability", "passed", mergeable_state or "mergeable"))

    if not checks_ready:
        blockers.append("live PR checks are not ready")
        checks.append(_check("live_pr_checks", "blocked", json.dumps(checks_payload.get("errors", []))[:300]))
    else:
        checks.append(_check("live_pr_checks", "passed", "ready"))

    checks.append(_check("live_pr_read_only", "passed", "broker pr-state made no writes"))
    return {
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
        "state": payload,
        "review_evidence_overrides": {"github_checks": "passed"} if checks_ready else {},
    }
