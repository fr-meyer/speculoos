"""Exact-head review request commands and legacy compatibility."""

from __future__ import annotations

import json
import re
import subprocess
from argparse import Namespace
from pathlib import Path
from typing import Any

from .actors import load_actor_profiles
from .github_pr_state import _author_payload, _broker_repo_alias, _mergeguez_evidence, _run_broker
from .reporting import emit_report
from .pullfrog_review import add_pullfrog_options as add_pullfrog_options, collect_pullfrog_review
from .role_models import (
    binding_sha256,
    canonical_role_bindings,
    sanitize_binding,
    validate_mergeguez_review_policy,
)

SHA_RE = re.compile(r"[0-9a-fA-F]{40}")
DEFAULT_FORBIDDEN_NATIVE_REVIEW_AUTHOR_LOGINS = {"mergeguez[bot]"}
READY_TO_REQUEST_STATUSES = {
    "missing",
    "stale",
    "pending",
    "pending-live-read",
    "commented",
    "failed",
    "skipped",
    "unavailable",
}
CURRENT_PASSED_STATUSES = {"approved", "passed", "success"}


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _safe_text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _positive_int(value: object) -> bool:
    try:
        return int(str(value).strip()) > 0
    except (TypeError, ValueError):
        return False


def _as_login_set(value: object) -> set[str]:
    if isinstance(value, list):
        return {str(item).strip().lower() for item in value if str(item).strip()}
    if isinstance(value, str) and value.strip():
        return {value.strip().lower()}
    return set()


def _reviewer_profile_name(reviewer: str) -> str:
    if reviewer in {"mergeguez", "mergeguez_review"}:
        return "mergeguez_review"
    return reviewer


def _forbidden_native_review_author_logins(
    args: Namespace,
    reviewer: str,
) -> tuple[set[str], str, str | None]:
    data, error = load_actor_profiles(Path(_safe_text(getattr(args, "repo", ".")) or "."))
    if error or not data:
        return set(DEFAULT_FORBIDDEN_NATIVE_REVIEW_AUTHOR_LOGINS), "fallback_default", error
    profiles = data.get("profiles") if isinstance(data.get("profiles"), dict) else {}
    profile_name = _reviewer_profile_name(reviewer)
    profile = profiles.get(profile_name) if isinstance(profiles.get(profile_name), dict) else {}
    if "forbidden_pr_author_logins_for_native_review" in profile:
        return (
            _as_login_set(profile.get("forbidden_pr_author_logins_for_native_review")),
            profile_name,
            None,
        )
    return set(DEFAULT_FORBIDDEN_NATIVE_REVIEW_AUTHOR_LOGINS), "fallback_default", None


def _sanitized_request_result(payload: dict[str, Any]) -> dict[str, Any]:
    allowed = {
        "repo",
        "number",
        "commented",
        "comment_url",
        "body",
        "prompt",
        "expected_sha",
        "reviewer",
    }
    return {key: payload.get(key) for key in allowed if key in payload}


def _run_mergeguez_review_request(
    args: Namespace,
    pr_number: str,
    expected_head_sha: str,
) -> tuple[dict[str, Any], str | None]:
    broker = getattr(args, "broker_command", None) or "mergeguez"
    repo = _broker_repo_alias(args)
    command = [
        broker,
        "user-mergeguez-review-comment",
        repo,
        pr_number,
        "--expected-sha",
        expected_head_sha,
        "--json",
    ]
    try:
        result = subprocess.run(command, check=False, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    except OSError as exc:
        return {}, f"broker Mergeguez review request failed to start: {exc}"
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        return {}, f"broker Mergeguez review request failed: {detail[:500]}"
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        return {}, f"broker Mergeguez review request returned invalid JSON: {exc}"
    if not isinstance(payload, dict):
        return {}, "broker Mergeguez review request JSON must be an object"
    return _sanitized_request_result(payload), None


def collect_request_review(args: Namespace) -> dict[str, Any]:
    if getattr(args, "reviewer", None) == "pullfrog":
        return collect_pullfrog_review(args)
    expected_base = _safe_text(getattr(args, "expected_base", None)) or args.base
    expected_head_branch = _safe_text(getattr(args, "expected_head_branch", None))
    expected_head_sha = _safe_text(getattr(args, "expected_head_sha", None)).lower()
    pr_number = _safe_text(getattr(args, "pr", None)).removeprefix("#")
    reviewer = _safe_text(getattr(args, "reviewer", None)) or "mergeguez"

    facts: dict[str, str] = {
        "reviewer": reviewer,
        "dry_run": "true" if getattr(args, "dry_run", False) else "false",
        "confirm_request": "true" if getattr(args, "confirm_request", False) else "false",
        "request_execution": "not-performed",
    }
    warnings: list[str] = []
    blockers: list[str] = []
    checks: list[dict[str, str]] = []
    request_result: dict[str, Any] = {}
    if getattr(args, "check_review_threads", False) or any(getattr(args, field, None) is not None for field in (
        "task", "pullfrog_receipt", "pullfrog_receipt_sha256", "expected_base_sha",
        "boussole_evidence_file", "boussole_evidence_sha256", "boussole_advisory_selection",
        "boussole_advisory_context_digest", "boussole_advisory_request_digest",
    )):
        blockers.append("legacy review cannot honor Pullfrog or task evidence options")
    review_binding = canonical_role_bindings("tmux")["review_model"]
    review_binding_record = sanitize_binding(review_binding)
    review_binding_record["sha256"] = binding_sha256(review_binding)
    review_policy_errors = validate_mergeguez_review_policy(
        Path(_safe_text(getattr(args, "repo", ".")) or "."),
        review_binding,
    )
    blockers.extend(review_policy_errors)
    facts["review_model"] = "mergeguez_review"
    facts["review_model_binding_sha256"] = review_binding_record["sha256"]
    checks.append(
        _check(
            "review_model_binding",
            "blocked" if review_policy_errors else "passed",
            "manifest.review_policy.mergeguez_review",
        )
    )
    forbidden_author_logins, forbidden_source, forbidden_error = _forbidden_native_review_author_logins(args, reviewer)
    facts["forbidden_native_review_author_logins"] = ",".join(sorted(forbidden_author_logins))
    facts["forbidden_native_review_author_source"] = forbidden_source
    if forbidden_error:
        warnings.append(f"could not read actor forbidden author policy; using default: {forbidden_error}")

    if reviewer not in {"mergeguez", "mergeguez_review"}:
        blockers.append("request-review supports only --reviewer mergeguez")
        checks.append(_check("reviewer", "blocked", reviewer or "missing"))
    else:
        checks.append(_check("reviewer", "passed", "mergeguez"))

    if not pr_number or not pr_number.isdigit() or int(pr_number) < 1:
        blockers.append("request-review needs a positive --pr number")
        checks.append(_check("pr_number", "blocked", pr_number or "missing"))
    else:
        checks.append(_check("pr_number", "passed", f"PR #{pr_number}"))

    if not expected_head_sha:
        blockers.append("request-review needs --expected-head-sha")
        checks.append(_check("expected_head_sha", "blocked", "missing"))
    elif not SHA_RE.fullmatch(expected_head_sha):
        blockers.append("request-review needs a 40-character --expected-head-sha")
        checks.append(_check("expected_head_sha", "blocked", expected_head_sha))
    else:
        checks.append(_check("expected_head_sha", "passed", expected_head_sha))

    payload: dict[str, Any] = {}
    if not blockers:
        payload_result, error = _run_broker(args, pr_number)
        if error:
            blockers.append(error)
            checks.append(_check("live_pr_state", "blocked", error))
        elif payload_result is None:
            blockers.append("broker pr-state returned no payload")
            checks.append(_check("live_pr_state", "blocked", "missing payload"))
        else:
            payload = payload_result
            checks.append(_check("live_pr_state", "passed", "broker pr-state read"))

    if payload:
        base = payload.get("base") if isinstance(payload.get("base"), dict) else {}
        head = payload.get("head") if isinstance(payload.get("head"), dict) else {}
        author = _author_payload(payload)
        checks_payload = payload.get("checks") if isinstance(payload.get("checks"), dict) else {}
        base_ref = _safe_text(base.get("ref"))
        head_ref = _safe_text(head.get("ref"))
        head_sha = _safe_text(head.get("sha")).lower()
        author_login = _safe_text(author.get("login"))
        author_type = _safe_text(author.get("type"))
        evidence = _mergeguez_evidence(payload, checks_payload, head_sha)
        evidence_status = _safe_text(evidence.get("status")).lower() or "missing"
        blocking_count = evidence.get("blocking_finding_count", evidence.get("blocking_findings_count"))

        facts.update(
            {
                "live_pr_number": _safe_text(payload.get("number")),
                "live_pr_state": _safe_text(payload.get("state")),
                "live_pr_url": _safe_text(payload.get("html_url")),
                "live_pr_base_branch": base_ref,
                "live_pr_head_branch": head_ref,
                "live_pr_head_sha": head_sha,
                "live_pr_author_login": author_login,
                "live_pr_author_type": author_type,
                "live_mergeguez_review_status": evidence_status,
                "live_mergeguez_review_evidence_ref": _safe_text(evidence.get("evidence_ref")),
                "live_mergeguez_review_reviewed_head_sha": _safe_text(evidence.get("reviewed_head_sha")),
                "live_mergeguez_review_blocking_finding_count": _safe_text(blocking_count),
            }
        )

        if _safe_text(payload.get("number")) != pr_number:
            blockers.append(f"live PR number mismatch: expected {pr_number}, got {payload.get('number')}")
            checks.append(_check("live_pr_number", "blocked", _safe_text(payload.get("number"))))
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
            warnings.append("no --expected-head-branch supplied for review request")
            checks.append(_check("live_pr_head_branch", "warning", head_ref or "not supplied"))
        if head_sha != expected_head_sha:
            blockers.append(f"live PR head SHA mismatch: expected {expected_head_sha}, got {head_sha or 'unknown'}")
            checks.append(_check("live_pr_head_sha", "blocked", head_sha or "unknown"))
        else:
            checks.append(_check("live_pr_head_sha", "passed", head_sha))
        if reviewer in {"mergeguez", "mergeguez_review"}:
            if not author_login:
                blockers.append("broker pr-state did not report PR author; cannot verify native Mergeguez review is allowed")
                checks.append(_check("live_pr_author", "blocked", "missing"))
            elif author_login.lower() in forbidden_author_logins:
                blockers.append(f"Mergeguez cannot submit native approval on a PR authored by {author_login}")
                checks.append(_check("live_pr_author", "blocked", author_login))
            else:
                checks.append(_check("live_pr_author", "passed", author_login))

        if evidence_status in CURRENT_PASSED_STATUSES and _positive_int(blocking_count):
            blockers.append("Mergeguez evidence has unresolved blocking findings for this head")
            checks.append(_check("mergeguez_needs_request", "blocked", f"{evidence_status} with blockers"))
        elif evidence_status in CURRENT_PASSED_STATUSES and not getattr(args, "force", False):
            blockers.append("Mergeguez review evidence is already current; use --force to request another review")
            checks.append(_check("mergeguez_needs_request", "blocked", evidence_status))
        elif evidence_status in CURRENT_PASSED_STATUSES:
            warnings.append("forcing Mergeguez review request even though current evidence is already approved")
            checks.append(_check("mergeguez_needs_request", "warning", evidence_status))
        elif evidence_status in READY_TO_REQUEST_STATUSES:
            checks.append(_check("mergeguez_needs_request", "passed", evidence_status))
        else:
            warnings.append(f"unknown Mergeguez evidence status before request: {evidence_status}")
            checks.append(_check("mergeguez_needs_request", "warning", evidence_status))

    if blockers:
        status = "blocked"
    elif getattr(args, "dry_run", False):
        status = "ok"
        checks.append(_check("write_boundary", "passed", "dry-run requested; no review request performed"))
    elif not getattr(args, "confirm_request", False):
        blockers.append("live review request needs --confirm-request")
        checks.append(_check("confirm_request", "blocked", "missing --confirm-request"))
        status = "blocked"
    else:
        request_result, error = _run_mergeguez_review_request(args, pr_number, expected_head_sha)
        if error:
            blockers.append(error)
            checks.append(_check("broker_review_request", "blocked", error))
            status = "blocked"
        else:
            facts["request_execution"] = "performed"
            checks.append(_check("broker_review_request", "passed", "mergeguez comment request"))
            status = "requested"

    return {
        "command": "request-review",
        "repo": _safe_text(getattr(args, "repo", ".")),
        "repo_slug": getattr(args, "repo_slug", None),
        "status": status,
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
        "review_model_binding": review_binding_record,
        "request_result": request_result,
    }


def request_review_command(args: Namespace) -> int:
    report = collect_request_review(args)
    emit_report(report, args.json)
    return 0 if report["status"] in {"ok", "requested"} else 1
