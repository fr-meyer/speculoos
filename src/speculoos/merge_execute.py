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


def _command_detail(result: subprocess.CompletedProcess[str]) -> str:
    return (result.stderr or result.stdout).strip()[:500]


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def _rev_parse(repo: Path, ref: str) -> str:
    result = _git(repo, "rev-parse", "--verify", f"{ref}^{{commit}}")
    if result.returncode != 0:
        return ""
    return result.stdout.strip().lower()


def _run_broker_sync_branch(
    *,
    broker_command: str,
    broker_repo: str,
    expected_base: str,
) -> tuple[dict[str, Any] | None, str | None]:
    if not broker_command:
        return None, "broker sync command is missing"
    if not broker_repo:
        return None, "broker repository alias is missing"
    command = [broker_command, "sync-branch", broker_repo, expected_base, "--json"]
    try:
        result = subprocess.run(command, check=False, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    except OSError as exc:
        return None, f"broker sync-branch failed to start: {exc}"
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        return None, f"broker sync-branch failed: {detail[:500]}"
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        return None, f"broker sync-branch returned invalid JSON: {exc}"
    if not isinstance(payload, dict):
        return None, "broker sync-branch JSON must be an object"
    return payload, None


def _select_verified_sync_ref(
    repo: Path,
    *,
    expected_base: str,
    expected_head: str,
) -> tuple[str, str, str]:
    candidates = [
        f"refs/remotes/origin/{expected_base}",
        f"refs/heads/{expected_base}",
    ]
    observed: list[str] = []
    for ref in candidates:
        head = _rev_parse(repo, ref)
        if not head:
            continue
        observed.append(f"{ref}={head}")
        if head == expected_head:
            return ref, head, ""
    detail = "; ".join(observed) if observed else "no local base ref"
    return "", "", detail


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


def _prepare_inline_metadata_checkout(
    repo: Path,
    *,
    expected_base: str,
    phase: str,
    expected_head: str | None = None,
    expected_head_label: str = "verified head",
    broker_command: str = "",
    broker_repo: str = "",
) -> dict[str, Any]:
    """Prepare the local base checkout before writing inline closeout metadata."""

    phase_key = phase.replace("-", "_")
    fact_key = f"post_merge_metadata_{phase_key}_checkout"
    facts: dict[str, str] = {fact_key: "requested"}
    warnings: list[str] = []
    blockers: list[str] = []
    checks: list[dict[str, str]] = []
    remote_ref = f"refs/remotes/origin/{expected_base}"
    sync_ref = remote_ref
    expected_head = _safe_text(expected_head).lower()

    branch_result = _git(repo, "rev-parse", "--abbrev-ref", "HEAD")
    if branch_result.returncode != 0:
        blockers.append(f"{phase} metadata checkout could not read the current branch")
        checks.append(_check(f"{fact_key}_branch", "blocked", _command_detail(branch_result)))
        current_branch = ""
    else:
        current_branch = branch_result.stdout.strip()
        facts[f"{fact_key}_branch_before"] = current_branch or "unknown"

    status_result = _git(repo, "status", "--porcelain")
    if status_result.returncode != 0:
        blockers.append(f"{phase} metadata checkout could not read worktree status")
        checks.append(_check(f"{fact_key}_clean", "blocked", _command_detail(status_result)))
    else:
        dirty = status_result.stdout.splitlines()
        if dirty:
            blockers.append(f"{phase} metadata checkout requires a clean worktree before sync/switch")
            checks.append(_check(f"{fact_key}_clean", "blocked", ", ".join(dirty)[:300]))
        else:
            checks.append(_check(f"{fact_key}_clean", "passed", "clean"))

    if not blockers:
        fetch_result = _git(repo, "fetch", "origin", f"+refs/heads/{expected_base}:{remote_ref}")
        if fetch_result.returncode != 0:
            detail = _command_detail(fetch_result)
            checks.append(_check(f"{fact_key}_fetch", "warning", detail))
            payload, error = _run_broker_sync_branch(
                broker_command=broker_command,
                broker_repo=broker_repo,
                expected_base=expected_base,
            )
            if error:
                warnings.append(f"{phase} metadata checkout broker sync unavailable after direct fetch failed")
                checks.append(_check(f"{fact_key}_broker_sync", "warning", error))
            else:
                remote_sha = _safe_text(payload.get("remote_sha")).lower()
                local_after = _safe_text(payload.get("local_after_sha")).lower()
                facts[f"{fact_key}_broker_sync"] = "performed"
                checks.append(_check(f"{fact_key}_broker_sync", "passed", local_after or remote_sha or expected_base))
            if not expected_head:
                blockers.append(
                    f"{phase} metadata checkout could not fetch origin/{expected_base} "
                    "and has no verified expected head for local fallback"
                )
                checks.append(_check(f"{fact_key}_local_ref_fallback", "blocked", "missing expected head"))
            else:
                fallback_ref, fallback_head, fallback_detail = _select_verified_sync_ref(
                    repo,
                    expected_base=expected_base,
                    expected_head=expected_head,
                )
                if not fallback_ref:
                    blockers.append(
                        f"{phase} metadata checkout could not fetch or broker-sync origin/{expected_base} "
                        f"to the {expected_head_label}"
                    )
                    checks.append(_check(f"{fact_key}_local_ref_fallback", "blocked", fallback_detail))
                else:
                    sync_ref = fallback_ref
                    facts[f"{fact_key}_sync_ref"] = sync_ref
                    facts[f"{fact_key}_remote_head"] = fallback_head
                    warnings.append(
                        f"{phase} metadata checkout used verified local {fallback_ref} "
                        "after direct fetch failed"
                    )
                    checks.append(_check(f"{fact_key}_local_ref_fallback", "passed", fallback_head))
        else:
            remote_head = _rev_parse(repo, remote_ref)
            facts[f"{fact_key}_remote_head"] = remote_head or "unknown"
            checks.append(_check(f"{fact_key}_fetch", "passed", remote_head or f"origin/{expected_base}"))
            if expected_head and remote_head != expected_head:
                blockers.append(
                    f"{phase} metadata checkout origin/{expected_base} "
                    f"does not match the {expected_head_label}"
                )
                checks.append(_check(f"{fact_key}_remote_head_expected", "blocked", remote_head or "unknown"))
            elif expected_head:
                checks.append(_check(f"{fact_key}_remote_head_expected", "passed", remote_head))

    if not blockers and current_branch != expected_base:
        switch_result = _git(repo, "switch", expected_base)
        if switch_result.returncode != 0:
            blockers.append(f"{phase} metadata checkout could not switch to {expected_base}")
            checks.append(_check(f"{fact_key}_switch", "blocked", _command_detail(switch_result)))
        else:
            checks.append(_check(f"{fact_key}_switch", "passed", f"{current_branch or 'detached'} -> {expected_base}"))
    elif not blockers:
        checks.append(_check(f"{fact_key}_switch", "passed", f"already on {expected_base}"))

    if not blockers:
        sync_result = _git(repo, "merge", "--ff-only", sync_ref)
        if sync_result.returncode != 0:
            blockers.append(f"{phase} metadata checkout could not fast-forward {expected_base}")
            checks.append(_check(f"{fact_key}_sync", "blocked", _command_detail(sync_result)))
        else:
            head_synced = _git(repo, "rev-parse", "HEAD").stdout.strip().lower()
            checks.append(_check(f"{fact_key}_sync", "passed", head_synced or expected_base))

    if not blockers:
        branch_after = _git(repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
        head_after = _git(repo, "rev-parse", "HEAD").stdout.strip().lower()
        dirty_after = _git(repo, "status", "--porcelain").stdout.splitlines()
        facts[f"{fact_key}_branch_after"] = branch_after or "unknown"
        facts[f"{fact_key}_head_after"] = head_after or "unknown"
        if branch_after != expected_base:
            blockers.append(f"{phase} metadata checkout expected {expected_base}, got {branch_after or 'unknown'}")
            checks.append(_check(f"{fact_key}_branch_after", "blocked", branch_after or "unknown"))
        else:
            checks.append(_check(f"{fact_key}_branch_after", "passed", branch_after))
        if dirty_after:
            blockers.append(f"{phase} metadata checkout left a dirty worktree")
            checks.append(_check(f"{fact_key}_clean_after", "blocked", ", ".join(dirty_after)[:300]))
        else:
            checks.append(_check(f"{fact_key}_clean_after", "passed", "clean"))
        remote_head = _safe_text(facts.get(f"{fact_key}_remote_head")).lower()
        if remote_head and head_after != remote_head:
            blockers.append(f"{phase} metadata checkout local HEAD does not match {sync_ref}")
            checks.append(_check(f"{fact_key}_head_after", "blocked", head_after or "unknown"))
        elif remote_head:
            checks.append(_check(f"{fact_key}_head_after", "passed", head_after))
        if expected_head and head_after != expected_head:
            blockers.append(f"{phase} metadata checkout local HEAD does not match the {expected_head_label}")
            checks.append(_check(f"{fact_key}_expected_head", "blocked", head_after or "unknown"))
        elif expected_head:
            checks.append(_check(f"{fact_key}_expected_head", "passed", head_after))

    facts[fact_key] = "blocked" if blockers else "ready"
    return {
        "status": "blocked" if blockers else "ready",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
    }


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
    if not blockers and not getattr(args, "dry_run", False) and metadata_commit_requested:
        live_base = plan.get("live_pr_state", {}).get("base") if isinstance(plan.get("live_pr_state"), dict) else {}
        live_base_sha = (
            _safe_text(plan["facts"].get("live_pr_base_sha"))
            or _safe_text(live_base.get("sha") if isinstance(live_base, dict) else "")
        ).lower()
        checkout = _prepare_inline_metadata_checkout(
            repo=Path(plan["repo"]),
            expected_base=expected_base,
            phase="pre-merge",
            expected_head=live_base_sha,
            expected_head_label="verified base head",
            broker_command=getattr(args, "broker_command", None) or "",
            broker_repo=_broker_repo_alias(args),
        )
        facts.update(checkout["facts"])
        warnings.extend(checkout["warnings"])
        checks.extend(checkout["checks"])
        if checkout["blockers"]:
            blockers.extend(checkout["blockers"])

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
                    merge_commit = (
                        _safe_text(post_merge_readback.get("evidence", {}).get("merge_commit"))
                        or _safe_text(merge_result.get("sha"))
                    )
                    checkout = _prepare_inline_metadata_checkout(
                        repo=Path(plan["repo"]),
                        expected_base=expected_base,
                        phase="post-merge",
                        expected_head=merge_commit,
                        expected_head_label="verified merge commit",
                        broker_command=getattr(args, "broker_command", None) or "",
                        broker_repo=_broker_repo_alias(args),
                    )
                    facts.update(checkout["facts"])
                    warnings.extend(checkout["warnings"])
                    checks.extend(checkout["checks"])
                    if checkout["blockers"]:
                        blockers.extend(checkout["blockers"])
                        status = "merged_metadata_blocked"
                        post_merge_metadata_commit = {
                            "status": "blocked",
                            "facts": checkout["facts"],
                            "warnings": checkout["warnings"],
                            "blockers": checkout["blockers"],
                            "checks": checkout["checks"],
                            "commit": {},
                        }
                    else:
                        post_merge_metadata_commit = apply_post_merge_metadata_commit(
                            repo=Path(plan["repo"]),
                            task=getattr(args, "task", None) or plan["facts"].get("post_merge_contract_task"),
                            expected_base=expected_base,
                            merge_commit=merge_commit,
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
