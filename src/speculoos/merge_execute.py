"""Live user_api merge execution."""

from __future__ import annotations

import json
import subprocess
from argparse import Namespace
from pathlib import Path
from typing import Any

from .closeout_contract import apply_post_merge_metadata_commit, collect_post_merge_readback
from .github_pr_state import _broker_repo_alias
from .merge_plan import collect_merge_plan
from .reporting import emit_report


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _safe_text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _approval_phrase(
    pr_number: str,
    expected_base: str,
    expected_head_branch: str,
    expected_head_sha: str,
    expected_user_login: str,
) -> str:
    return (
        f"approve user_api merge PR #{pr_number} base {expected_base} "
        f"head {expected_head_branch} sha {expected_head_sha} as {expected_user_login}"
    )


def _sanitized_merge_result(payload: dict[str, Any]) -> dict[str, Any]:
    allowed = {
        "repo",
        "number",
        "merged",
        "merge_method",
        "sha",
        "message",
        "base",
        "head_ref",
        "head_sha",
        "token_login",
        "expected_user_login",
        "expected_actor_login",
        "merged_by",
        "deleted_branch",
        "actor_verification",
        "token_material",
    }
    result = {key: payload.get(key) for key in allowed if key in payload and key != "token_material"}
    merged_by = result.get("merged_by")
    if isinstance(merged_by, dict):
        result["merged_by"] = {"login": merged_by.get("login")}
    result["token_material"] = "not_reported"
    return result


def _run_user_merge(
    args: Namespace,
    pr_number: str,
    expected_base: str,
    expected_head_branch: str,
    expected_head_sha: str,
) -> tuple[dict[str, Any] | None, str | None]:
    broker = getattr(args, "broker_command", None) or "mergeguez"
    repo = _broker_repo_alias(args)
    if getattr(args, "release_pr", False):
        command = [
            broker,
            "user-merge-release-pr",
            repo,
            pr_number,
            "--expected-base",
            expected_base,
            "--expected-head-branch",
            expected_head_branch,
            "--expected-head-sha",
            expected_head_sha,
            "--expected-user-login",
            args.expected_user_login,
            "--merge-method",
            args.merge_method,
            "--json",
        ]
    else:
        command = [
            broker,
            "user-merge-pr",
            repo,
            pr_number,
            "--expected-base",
            expected_base,
            "--expected-head-branch",
            expected_head_branch,
            "--expected-head-sha",
            expected_head_sha,
            "--expected-user-login",
            args.expected_user_login,
            "--merge-method",
            args.merge_method,
            "--json",
        ]
        if getattr(args, "delete_branch", False):
            command.insert(-1, "--delete-branch")

    try:
        result = subprocess.run(command, check=False, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    except OSError as exc:
        return None, f"broker user merge failed to start: {exc}"
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        return None, f"broker user merge failed: {detail[:500]}"
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        return None, f"broker user merge returned invalid JSON: {exc}"
    if not isinstance(payload, dict):
        return None, "broker user merge JSON must be an object"
    return _sanitized_merge_result(payload), None


def _write_evidence(path_value: object, report: dict[str, Any]) -> str | None:
    path_text = _safe_text(path_value)
    if not path_text:
        return None
    path = Path(path_text)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return str(path)


def _post_merge_metadata_request(args: Namespace, plan: dict[str, Any]) -> tuple[bool, str, list[dict[str, str]]]:
    requested = getattr(args, "post_merge_metadata_commit", None)
    contract_ready = plan.get("post_merge_contract") or {}
    has_ready_contract = (
        isinstance(contract_ready, dict)
        and bool(contract_ready)
        and plan.get("facts", {}).get("post_merge_contract") == "ready"
    )
    if requested is True:
        return True, "explicit", [_check("post_merge_metadata_default", "passed", "explicitly requested")]
    if requested is False:
        status = "warning" if has_ready_contract else "passed"
        detail = "explicitly disabled despite post_merge_expected" if has_ready_contract else "explicitly disabled"
        return False, "disabled", [_check("post_merge_metadata_default", status, detail)]
    if has_ready_contract:
        return True, "auto-contract", [_check("post_merge_metadata_default", "passed", "auto-enabled from post_merge_expected")]
    return False, "not-applicable", [_check("post_merge_metadata_default", "passed", "no post_merge_expected contract")]


def collect_merge_execute(args: Namespace) -> dict[str, Any]:
    args.live_check = True
    expected_base = _safe_text(getattr(args, "expected_base", None)) or args.base
    expected_head_branch = _safe_text(getattr(args, "expected_head_branch", None))
    expected_head_sha = _safe_text(getattr(args, "expected_head_sha", None)).lower()

    plan = collect_merge_plan(args)
    facts = dict(plan["facts"])
    metadata_commit_requested, metadata_commit_mode, metadata_commit_checks = _post_merge_metadata_request(args, plan)
    facts.update(
        {
            "dry_run": "true" if getattr(args, "dry_run", False) else "false",
            "expected_user_login": args.expected_user_login,
            "release_pr": "true" if getattr(args, "release_pr", False) else "false",
            "merge_execution": "not-performed",
            "post_merge_readback": "not-performed",
            "post_merge_metadata_commit": "requested" if metadata_commit_requested else "not-requested",
            "post_merge_metadata_commit_mode": metadata_commit_mode,
        }
    )
    blockers = list(plan["blockers"])
    warnings = list(plan["warnings"])
    checks = list(plan["checks"])
    checks.extend(metadata_commit_checks)

    pr_number = _safe_text(plan["facts"].get("pr_number"))
    approval_prompt = _approval_phrase(
        pr_number,
        expected_base,
        expected_head_branch,
        expected_head_sha,
        args.expected_user_login,
    )
    approval = _safe_text(getattr(args, "approval", None))

    if plan["facts"].get("merge_actor") != "user_api":
        blockers.append("merge-execute only supports the user_api merge actor")
        checks.append(_check("merge_actor", "blocked", _safe_text(plan["facts"].get("merge_actor"))))
    if not expected_head_branch:
        blockers.append("merge-execute needs --expected-head-branch")
        checks.append(_check("expected_head_branch", "blocked", "missing"))

    if approval != approval_prompt:
        blockers.append("explicit approval text did not match the required merge approval phrase")
        checks.append(_check("explicit_approval", "blocked", "approval phrase mismatch"))
    else:
        checks.append(_check("explicit_approval", "passed", "approval phrase matched exact PR/base/head/SHA/user"))

    merge_result: dict[str, Any] = {}
    post_merge_readback: dict[str, Any] = {}
    post_merge_metadata_commit: dict[str, Any] = {}
    if blockers:
        status = "blocked"
    elif getattr(args, "dry_run", False):
        status = "ok"
        checks.append(_check("write_boundary", "passed", "dry-run requested; no merge performed"))
    else:
        payload, error = _run_user_merge(args, pr_number, expected_base, expected_head_branch, expected_head_sha)
        if error:
            blockers.append(error)
            checks.append(_check("broker_user_merge", "blocked", error))
            status = "blocked"
        else:
            merge_result = payload or {}
            merged_by = merge_result.get("merged_by") if isinstance(merge_result.get("merged_by"), dict) else {}
            if merge_result.get("merged") is not True:
                blockers.append("broker did not report merged=true")
                checks.append(_check("broker_user_merge", "blocked", "merged flag missing"))
                status = "blocked"
            elif merged_by.get("login") != args.expected_user_login:
                blockers.append("broker merged_by.login verification failed")
                checks.append(_check("merged_by_login", "blocked", _safe_text(merged_by.get("login"))))
                status = "blocked"
            else:
                facts["merge_execution"] = "performed"
                checks.append(_check("broker_user_merge", "passed", "broker reported merged=true"))
                checks.append(_check("merged_by_login", "passed", _safe_text(merged_by.get("login"))))
                status = "merged"
                expected_delete_branch = bool(getattr(args, "delete_branch", False))
                post_merge_readback = collect_post_merge_readback(
                    args,
                    pr_number=pr_number,
                    expected_base=expected_base,
                    expected_head_branch=expected_head_branch,
                    expected_head_sha=expected_head_sha,
                    expected_actor_login=args.expected_user_login,
                    expected_delete_branch_after_merge=expected_delete_branch,
                    merge_result=merge_result,
                )
                facts.update(post_merge_readback["facts"])
                warnings.extend(post_merge_readback["warnings"])
                checks.extend(post_merge_readback["checks"])
                if post_merge_readback["blockers"]:
                    blockers.extend(post_merge_readback["blockers"])
                    status = "merged_unverified"
                elif metadata_commit_requested:
                    post_merge_metadata_commit = apply_post_merge_metadata_commit(
                        repo=Path(plan["repo"]),
                        task=getattr(args, "task", None) or plan["facts"].get("post_merge_contract_task"),
                        expected_base=expected_base,
                        merge_commit=_safe_text(post_merge_readback.get("evidence", {}).get("merge_commit"))
                        or _safe_text(merge_result.get("sha")),
                        readback=post_merge_readback,
                        commit_message=getattr(args, "post_merge_commit_message", None),
                    )
                    facts.update(post_merge_metadata_commit["facts"])
                    warnings.extend(post_merge_metadata_commit["warnings"])
                    checks.extend(post_merge_metadata_commit["checks"])
                    if post_merge_metadata_commit["blockers"]:
                        blockers.extend(post_merge_metadata_commit["blockers"])
                        status = "merged_metadata_blocked"
                    elif post_merge_metadata_commit["status"] == "committed":
                        status = "merged_metadata_recorded"

    report = {
        "command": "merge-execute",
        "repo": plan["repo"],
        "repo_slug": args.repo_slug,
        "status": status,
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
        "approval_prompt": approval_prompt,
        "merge_result": merge_result,
        "post_merge_readback": post_merge_readback,
        "post_merge_metadata_commit": post_merge_metadata_commit,
        "preflight": {
            "command": plan["command"],
            "status": plan["status"],
            "facts": plan["facts"],
            "blockers": plan["blockers"],
            "warnings": plan["warnings"],
            "review_evidence": plan["review_evidence"],
            "live_pr_state": plan["live_pr_state"],
            "post_merge_contract": plan.get("post_merge_contract", {}),
        },
    }
    evidence_file = _safe_text(getattr(args, "evidence_file", None))
    if evidence_file:
        report["facts"]["evidence_file"] = evidence_file
        report["checks"].append(_check("sanitized_evidence_file", "passed", evidence_file))
        _write_evidence(evidence_file, report)
    return report


def merge_execute_command(args: Namespace) -> int:
    report = collect_merge_execute(args)
    emit_report(report, args.json)
    return 0 if report["status"] in {"ok", "merged", "merged_metadata_recorded"} else 1
