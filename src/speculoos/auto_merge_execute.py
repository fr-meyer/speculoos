"""Policy-gated auto-merge execution."""

from __future__ import annotations

import json
import subprocess
from argparse import Namespace
from pathlib import Path
from typing import Any

from .github_pr_state import _broker_repo_alias
from .merge_execute import _sanitized_merge_result
from .merge_plan import collect_merge_plan
from .reporting import emit_report


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _safe_text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _run_app_merge(
    args: Namespace,
    *,
    pr_number: str,
    expected_base: str,
    expected_head_branch: str,
    expected_head_sha: str,
    expected_actor_login: str,
) -> tuple[dict[str, Any] | None, str | None]:
    broker = getattr(args, "broker_command", None) or "mergeguez"
    command = [
        broker,
        "merge-pr",
        _broker_repo_alias(args),
        pr_number,
        "--expected-base",
        expected_base,
        "--expected-head-branch",
        expected_head_branch,
        "--expected-head-sha",
        expected_head_sha,
        "--expected-actor-login",
        expected_actor_login,
        "--merge-method",
        args.merge_method,
        "--json",
    ]
    try:
        result = subprocess.run(command, check=False, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    except OSError as exc:
        return None, f"broker app merge failed to start: {exc}"
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        return None, f"broker app merge failed: {detail[:500]}"
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        return None, f"broker app merge returned invalid JSON: {exc}"
    if not isinstance(payload, dict):
        return None, "broker app merge JSON must be an object"
    return _sanitized_merge_result(payload), None


def _write_evidence(path_value: object, report: dict[str, Any]) -> None:
    path_text = _safe_text(path_value)
    if not path_text:
        return
    path = Path(path_text)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def collect_auto_merge_execute(args: Namespace) -> dict[str, Any]:
    args.live_check = True
    expected_base = _safe_text(getattr(args, "expected_base", None)) or args.base
    expected_head_branch = _safe_text(getattr(args, "expected_head_branch", None))
    expected_head_sha = _safe_text(getattr(args, "expected_head_sha", None)).lower()
    plan = collect_merge_plan(args)
    auto_merge = plan.get("auto_merge", {}) if isinstance(plan.get("auto_merge"), dict) else {}
    facts = dict(plan["facts"])
    facts.update(
        {
            "auto_merge_execution": "not-performed",
            "confirm_auto_merge": "true" if getattr(args, "confirm_auto_merge", False) else "false",
            "dry_run": "false" if getattr(args, "confirm_auto_merge", False) else "true",
        }
    )
    blockers = list(plan["blockers"])
    warnings = list(plan["warnings"])
    checks = list(plan["checks"])

    actor_name = _safe_text(auto_merge.get("actor"))
    expected_actor_login = _safe_text(getattr(args, "expected_actor_login", None))
    profiles = ((plan.get("actor_profile") or {}).get("details") if isinstance(plan.get("actor_profile"), dict) else {})
    if actor_name != _safe_text(plan["facts"].get("merge_actor")):
        profiles = {}
    if not expected_actor_login:
        # Prefer the auto_merge actor profile from branch policy when the caller
        # supplied --actor; otherwise this must be provided explicitly.
        expected_actor_login = _safe_text(profiles.get("bot_login") if isinstance(profiles, dict) else "")

    if auto_merge.get("enabled") is not True:
        blockers.append("auto-merge execution requires auto_merge.enabled=true")
        checks.append(_check("auto_merge_enabled", "blocked", str(auto_merge.get("status", "disabled"))))
    elif auto_merge.get("eligible") is not True:
        blockers.append("auto-merge execution requires an eligible auto_merge report")
        checks.append(_check("auto_merge_eligible", "blocked", str(auto_merge.get("status", "blocked"))))
    else:
        checks.append(_check("auto_merge_eligible", "passed", actor_name))

    if auto_merge.get("delete_branch") is True:
        blockers.append("auto-merge execution does not delete branches in this slice")
        checks.append(_check("auto_merge_branch_deletion", "blocked", "delete_branch=true"))

    if actor_name != "mergeguez_dev_merge":
        blockers.append("auto-merge execution currently supports only mergeguez_dev_merge")
        checks.append(_check("auto_merge_actor", "blocked", actor_name or "missing"))
    if not expected_actor_login:
        blockers.append("auto-merge execution needs --expected-actor-login")
        checks.append(_check("expected_actor_login", "blocked", "missing"))
    else:
        checks.append(_check("expected_actor_login", "passed", expected_actor_login))

    merge_result: dict[str, Any] = {}
    if blockers:
        status = "blocked"
    elif not getattr(args, "confirm_auto_merge", False):
        status = "ok"
        checks.append(_check("write_boundary", "passed", "no --confirm-auto-merge; no merge performed"))
    else:
        payload, error = _run_app_merge(
            args,
            pr_number=_safe_text(plan["facts"].get("pr_number")),
            expected_base=expected_base,
            expected_head_branch=expected_head_branch,
            expected_head_sha=expected_head_sha,
            expected_actor_login=expected_actor_login,
        )
        if error:
            blockers.append(error)
            checks.append(_check("broker_app_merge", "blocked", error))
            status = "blocked"
        else:
            merge_result = _sanitized_merge_result(payload or {})
            merged_by = merge_result.get("merged_by") if isinstance(merge_result.get("merged_by"), dict) else {}
            if merge_result.get("merged") is not True:
                blockers.append("broker did not report merged=true")
                checks.append(_check("broker_app_merge", "blocked", "merged flag missing"))
                status = "blocked"
            elif merged_by.get("login") != expected_actor_login:
                blockers.append("broker merged_by.login verification failed")
                checks.append(_check("merged_by_login", "blocked", _safe_text(merged_by.get("login"))))
                status = "blocked"
            else:
                facts["auto_merge_execution"] = "performed"
                checks.append(_check("broker_app_merge", "passed", "broker reported merged=true"))
                checks.append(_check("merged_by_login", "passed", expected_actor_login))
                status = "merged"

    report = {
        "command": "auto-merge-execute",
        "repo": plan["repo"],
        "repo_slug": args.repo_slug,
        "status": status,
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
        "auto_merge": auto_merge,
        "merge_result": merge_result,
        "preflight": {
            "command": plan["command"],
            "status": plan["status"],
            "facts": plan["facts"],
            "blockers": plan["blockers"],
            "warnings": plan["warnings"],
            "review_evidence": plan["review_evidence"],
            "live_pr_state": plan["live_pr_state"],
        },
    }
    evidence_file = _safe_text(getattr(args, "evidence_file", None))
    if evidence_file:
        report["facts"]["evidence_file"] = evidence_file
        report["checks"].append(_check("sanitized_evidence_file", "passed", evidence_file))
        _write_evidence(evidence_file, report)
    return report


def auto_merge_execute_command(args: Namespace) -> int:
    report = collect_auto_merge_execute(args)
    emit_report(report, args.json)
    return 0 if report["status"] in {"ok", "merged"} else 1
