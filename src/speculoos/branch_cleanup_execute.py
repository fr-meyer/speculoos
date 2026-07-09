"""Policy-gated branch cleanup execution."""

from __future__ import annotations

import json
import subprocess
from argparse import Namespace
from pathlib import Path
from typing import Any

from .github_pr_state import _broker_repo_alias
from .merge_plan import collect_merge_plan
from .reporting import emit_report


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _safe_text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _sanitized_cleanup_result(payload: dict[str, Any]) -> dict[str, Any]:
    allowed = {
        "repo",
        "number",
        "branch",
        "expected_sha",
        "remote_sha",
        "remote_branch_exists",
        "dry_run",
        "deleted",
    }
    return {key: payload.get(key) for key in allowed if key in payload}


def _run_branch_cleanup(
    args: Namespace,
    *,
    pr_number: str,
    expected_head_branch: str,
    expected_head_sha: str,
) -> tuple[dict[str, Any] | None, str | None]:
    broker = getattr(args, "broker_command", None) or "mergeguez"
    command = [
        broker,
        "delete-merged-pr-branch",
        _broker_repo_alias(args),
        pr_number,
        "--expected-branch",
        expected_head_branch,
        "--expected-sha",
        expected_head_sha,
        "--json",
    ]
    try:
        result = subprocess.run(command, check=False, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    except OSError as exc:
        return None, f"broker branch cleanup failed to start: {exc}"
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        return None, f"broker branch cleanup failed: {detail[:500]}"
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        return None, f"broker branch cleanup returned invalid JSON: {exc}"
    if not isinstance(payload, dict):
        return None, "broker branch cleanup JSON must be an object"
    return _sanitized_cleanup_result(payload), None


def _write_evidence(path_value: object, report: dict[str, Any]) -> None:
    path_text = _safe_text(path_value)
    if not path_text:
        return
    path = Path(path_text)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def collect_branch_cleanup_execute(args: Namespace) -> dict[str, Any]:
    args.live_check = True
    if not hasattr(args, "merge_method"):
        args.merge_method = "merge"
    expected_base = _safe_text(getattr(args, "expected_base", None)) or args.base
    expected_head_branch = _safe_text(getattr(args, "expected_head_branch", None))
    expected_head_sha = _safe_text(getattr(args, "expected_head_sha", None)).lower()
    plan = collect_merge_plan(args)
    branch_cleanup = plan.get("branch_cleanup", {}) if isinstance(plan.get("branch_cleanup"), dict) else {}
    facts = dict(plan["facts"])
    facts.update(
        {
            "branch_cleanup_execution": "not-performed",
            "confirm_branch_cleanup": "true" if getattr(args, "confirm_branch_cleanup", False) else "false",
            "dry_run": "false" if getattr(args, "confirm_branch_cleanup", False) else "true",
            "expected_base_branch": expected_base,
            "expected_head_branch": expected_head_branch or facts.get("expected_head_branch", "not-supplied"),
            "expected_head_sha": expected_head_sha or facts.get("expected_head_sha", "unknown"),
        }
    )
    blockers: list[str] = []
    warnings = list(plan["warnings"])
    checks = list(plan["checks"])
    checks.extend(branch_cleanup.get("checks", []) if isinstance(branch_cleanup.get("checks"), list) else [])

    pr_number = _safe_text(plan["facts"].get("pr_number"))
    if branch_cleanup.get("enabled") is not True:
        blockers.append("branch cleanup execution requires delete_branch_after_merge=true")
        checks.append(_check("branch_cleanup_enabled", "blocked", str(branch_cleanup.get("status", "disabled"))))
    elif branch_cleanup.get("eligible") is not True:
        blockers.append("branch cleanup execution requires an eligible branch_cleanup report")
        checks.append(_check("branch_cleanup_eligible", "blocked", str(branch_cleanup.get("status", "blocked"))))
    else:
        checks.append(_check("branch_cleanup_eligible", "passed", _safe_text(branch_cleanup.get("target_branch"))))

    if not expected_head_branch:
        blockers.append("branch cleanup execution needs --expected-head-branch")
        checks.append(_check("expected_head_branch", "blocked", "missing"))
    if not expected_head_sha:
        blockers.append("branch cleanup execution needs --expected-head-sha")
        checks.append(_check("expected_head_sha", "blocked", "missing"))

    cleanup_result: dict[str, Any] = {}
    if blockers:
        status = "blocked"
    elif not getattr(args, "confirm_branch_cleanup", False):
        status = "ok"
        checks.append(_check("write_boundary", "passed", "no --confirm-branch-cleanup; no branch deletion performed"))
    else:
        payload, error = _run_branch_cleanup(
            args,
            pr_number=pr_number,
            expected_head_branch=expected_head_branch,
            expected_head_sha=expected_head_sha,
        )
        if error:
            blockers.append(error)
            checks.append(_check("broker_branch_cleanup", "blocked", error))
            status = "blocked"
        else:
            cleanup_result = payload or {}
            result_number = _safe_text(cleanup_result.get("number"))
            result_branch = _safe_text(cleanup_result.get("branch"))
            result_sha = _safe_text(cleanup_result.get("expected_sha")).lower()
            if result_number != pr_number:
                blockers.append("broker branch cleanup PR number verification failed")
                checks.append(_check("broker_branch_cleanup_pr", "blocked", result_number or "missing"))
                status = "blocked"
            elif result_branch != expected_head_branch:
                blockers.append("broker branch cleanup branch verification failed")
                checks.append(_check("broker_branch_cleanup_branch", "blocked", result_branch or "missing"))
                status = "blocked"
            elif result_sha != expected_head_sha:
                blockers.append("broker branch cleanup SHA verification failed")
                checks.append(_check("broker_branch_cleanup_sha", "blocked", result_sha or "missing"))
                status = "blocked"
            elif cleanup_result.get("deleted") is True:
                facts["branch_cleanup_execution"] = "performed"
                checks.append(_check("broker_branch_cleanup", "passed", "branch deleted"))
                status = "deleted"
            elif cleanup_result.get("remote_branch_exists") is False:
                facts["branch_cleanup_execution"] = "already-absent"
                checks.append(_check("broker_branch_cleanup", "passed", "branch already absent"))
                status = "cleaned"
            else:
                blockers.append("broker branch cleanup did not delete the branch")
                checks.append(_check("broker_branch_cleanup", "blocked", "deleted=false"))
                status = "blocked"

    report = {
        "command": "branch-cleanup-execute",
        "repo": plan["repo"],
        "repo_slug": args.repo_slug,
        "status": status,
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
        "branch_cleanup": branch_cleanup,
        "branch_cleanup_result": cleanup_result,
        "preflight": {
            "command": plan["command"],
            "status": plan["status"],
            "facts": plan["facts"],
            "blockers": plan["blockers"],
            "warnings": plan["warnings"],
            "branch_cleanup": branch_cleanup,
            "live_pr_state": plan["live_pr_state"],
        },
    }
    evidence_file = _safe_text(getattr(args, "evidence_file", None))
    if evidence_file:
        report["facts"]["evidence_file"] = evidence_file
        report["checks"].append(_check("sanitized_evidence_file", "passed", evidence_file))
        _write_evidence(evidence_file, report)
    return report


def branch_cleanup_execute_command(args: Namespace) -> int:
    report = collect_branch_cleanup_execute(args)
    emit_report(report, args.json)
    return 0 if report["status"] in {"ok", "deleted", "cleaned"} else 1
