"""Live review trigger command."""

from __future__ import annotations

import json
import subprocess
from argparse import Namespace
from typing import Any

from .github_pr_state import _broker_repo_alias, _pullfrog_evidence, _run_broker
from .reporting import emit_report


READY_TO_TRIGGER_STATUSES = {"missing", "stale", "pending", "commented", "failed", "skipped"}
CURRENT_PASSED_STATUSES = {"approved", "passed", "success"}


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _safe_text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _sanitized_trigger_result(payload: dict[str, Any]) -> dict[str, Any]:
    allowed = {
        "repo",
        "number",
        "workflow",
        "ref",
        "dispatched",
        "commented",
        "comment_url",
        "body",
        "prompt",
    }
    return {key: payload.get(key) for key in allowed if key in payload}


def _run_review_trigger(args: Namespace, pr_number: str, expected_base: str) -> tuple[dict[str, Any], str | None]:
    broker = getattr(args, "broker_command", None) or "mergeguez"
    repo = _broker_repo_alias(args)
    method = getattr(args, "method", "dispatch")
    if method == "dispatch":
        ref = _safe_text(getattr(args, "ref", None)) or expected_base
        command = [broker, "pullfrog-dispatch", repo, pr_number, "--ref", ref, "--json"]
    else:
        command = [broker, "pullfrog-comment", repo, pr_number, "--json"]

    try:
        result = subprocess.run(command, check=False, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    except OSError as exc:
        return {}, f"broker review trigger failed to start: {exc}"
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        return {}, f"broker review trigger failed: {detail[:500]}"
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        return {}, f"broker review trigger returned invalid JSON: {exc}"
    if not isinstance(payload, dict):
        return {}, "broker review trigger JSON must be an object"
    return _sanitized_trigger_result(payload), None


def collect_review_trigger(args: Namespace) -> dict[str, Any]:
    expected_base = _safe_text(getattr(args, "expected_base", None)) or args.base
    expected_head_branch = _safe_text(getattr(args, "expected_head_branch", None))
    expected_head_sha = _safe_text(getattr(args, "expected_head_sha", None)).lower()
    pr_number = _safe_text(getattr(args, "pr", None))
    reviewer = _safe_text(getattr(args, "reviewer", None)) or "pullfrog"

    facts: dict[str, str] = {
        "reviewer": reviewer,
        "method": _safe_text(getattr(args, "method", None)) or "dispatch",
        "dry_run": "true" if getattr(args, "dry_run", False) else "false",
        "confirm_trigger": "true" if getattr(args, "confirm_trigger", False) else "false",
        "trigger_execution": "not-performed",
    }
    warnings: list[str] = []
    blockers: list[str] = []
    checks: list[dict[str, str]] = []
    trigger_result: dict[str, Any] = {}

    if reviewer != "pullfrog":
        blockers.append("review-trigger currently supports only --reviewer pullfrog")
        checks.append(_check("reviewer", "blocked", reviewer))
    else:
        checks.append(_check("reviewer", "passed", "pullfrog"))

    if not pr_number or not pr_number.isdigit() or int(pr_number) < 1:
        blockers.append("review-trigger needs a positive --pr number")
        checks.append(_check("pr_number", "blocked", pr_number or "missing"))
    else:
        checks.append(_check("pr_number", "passed", f"PR #{pr_number}"))

    if not expected_head_sha:
        blockers.append("review-trigger needs --expected-head-sha")
        checks.append(_check("expected_head_sha", "blocked", "missing"))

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
        checks_payload = payload.get("checks") if isinstance(payload.get("checks"), dict) else {}
        base_ref = _safe_text(base.get("ref"))
        head_ref = _safe_text(head.get("ref"))
        head_sha = _safe_text(head.get("sha")).lower()
        evidence = _pullfrog_evidence(payload, checks_payload, head_sha)
        evidence_status = evidence.get("status", "missing")

        facts.update(
            {
                "live_pr_number": _safe_text(payload.get("number")),
                "live_pr_state": _safe_text(payload.get("state")),
                "live_pr_url": _safe_text(payload.get("html_url")),
                "live_pr_base_branch": base_ref,
                "live_pr_head_branch": head_ref,
                "live_pr_head_sha": head_sha,
                "live_pullfrog_status": evidence_status,
                "live_pullfrog_evidence_ref": evidence.get("evidence_ref", ""),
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
            warnings.append("no --expected-head-branch supplied for review trigger")
            checks.append(_check("live_pr_head_branch", "warning", head_ref or "not supplied"))
        if head_sha != expected_head_sha:
            blockers.append(f"live PR head SHA mismatch: expected {expected_head_sha}, got {head_sha or 'unknown'}")
            checks.append(_check("live_pr_head_sha", "blocked", head_sha or "unknown"))
        else:
            checks.append(_check("live_pr_head_sha", "passed", head_sha))

        if evidence_status in CURRENT_PASSED_STATUSES and not getattr(args, "force", False):
            blockers.append("Pullfrog evidence is already current; use --force to trigger another review")
            checks.append(_check("pullfrog_needs_trigger", "blocked", evidence_status))
        elif evidence_status in CURRENT_PASSED_STATUSES:
            warnings.append("forcing Pullfrog trigger even though current evidence is already approved")
            checks.append(_check("pullfrog_needs_trigger", "warning", evidence_status))
        elif evidence_status in READY_TO_TRIGGER_STATUSES:
            checks.append(_check("pullfrog_needs_trigger", "passed", evidence_status))
        else:
            warnings.append(f"unknown Pullfrog evidence status before trigger: {evidence_status}")
            checks.append(_check("pullfrog_needs_trigger", "warning", evidence_status))

    if blockers:
        status = "blocked"
    elif getattr(args, "dry_run", False):
        status = "ok"
        checks.append(_check("write_boundary", "passed", "dry-run requested; no review trigger performed"))
    elif not getattr(args, "confirm_trigger", False):
        blockers.append("live review trigger needs --confirm-trigger")
        checks.append(_check("confirm_trigger", "blocked", "missing --confirm-trigger"))
        status = "blocked"
    else:
        trigger_result, error = _run_review_trigger(args, pr_number, expected_base)
        if error:
            blockers.append(error)
            checks.append(_check("broker_review_trigger", "blocked", error))
            status = "blocked"
        else:
            facts["trigger_execution"] = "performed"
            checks.append(_check("broker_review_trigger", "passed", facts["method"]))
            status = "triggered"

    return {
        "command": "review-trigger",
        "repo": _safe_text(getattr(args, "repo", ".")),
        "repo_slug": getattr(args, "repo_slug", None),
        "status": status,
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
        "trigger_result": trigger_result,
    }


def review_trigger_command(args: Namespace) -> int:
    report = collect_review_trigger(args)
    emit_report(report, args.json)
    return 0 if report["status"] in {"ok", "triggered"} else 1
