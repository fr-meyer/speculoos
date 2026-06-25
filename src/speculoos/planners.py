"""Dry-run workflow planners."""

from __future__ import annotations

from argparse import Namespace
from datetime import date
from pathlib import Path
from typing import Any

from .preflight import collect_preflight
from .reporting import emit_report
from .status import collect_status
from .surfaces import add_project_content, broker_repo_alias, load_github_surface, needs_project_sync, update_issue


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _plan_report(
    command: str,
    args: Namespace,
    facts: dict[str, str],
    checks: list[dict[str, str]],
    blockers: list[str],
    warnings: list[str],
    planned_actions: list[str],
) -> dict[str, Any]:
    facts["dry_run"] = "true"
    return {
        "command": command,
        "repo": facts.get("repo_root") or facts.get("repo", ""),
        "repo_slug": getattr(args, "repo_slug", None),
        "task": getattr(args, "task", None),
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks + [_check("dry_run_boundary", "passed", "no writes performed")],
        "planned_actions": planned_actions,
    }


def start_command(args: Namespace) -> int:
    preflight = collect_preflight(args)
    facts = dict(preflight["facts"])
    blockers = list(preflight["blockers"])
    warnings = list(preflight["warnings"])
    checks = list(preflight["checks"])
    branch = facts.get("planned_branch", "unknown")
    planned = [
        f"create or reuse branch {branch}",
        "create or update .speculoos task metadata",
        "optionally create GitHub issue/Project/Vibe surfaces",
        "run configured validation commands",
    ]
    report = _plan_report("start", args, facts, checks, blockers, warnings, planned)
    emit_report(report, args.json)
    return 1 if report["blockers"] else 0


def surface_sync_command(args: Namespace) -> int:
    status = collect_status(args.repo, args.base, args.repo_slug)
    facts = dict(status["facts"])
    blockers = list(status["blockers"])
    warnings = list(status["warnings"])
    checks: list[dict[str, str]] = []
    root = Path(status["repo"])
    github_surface = load_github_surface(root)
    github_metadata = dict(github_surface.get("metadata", {}))
    for relative in (
        ".speculoos/manifest.yaml",
        ".speculoos/surfaces/github.yaml",
        ".speculoos/surfaces/vibe-kanban.yaml",
    ):
        exists = (root / relative).exists()
        checks.append(_check(f"surface_file:{relative}", "passed" if exists else "blocked"))
        if not exists:
            blockers.append(f"missing {relative}")
    planned = [
        "compare manifest task and branch facts",
        "compare recorded GitHub issue/PR/Project IDs when supplied",
        "compare recorded Vibe task ID when supplied",
    ]
    for key in ("issue", "pr", "project_item", "vibe_task"):
        value = getattr(args, key, None)
        if value:
            facts[f"surface.{key}"] = str(value)

    issue_arg = str(args.issue or "").strip()
    pr_arg = str(args.pr or "").strip()
    issue = issue_arg or ("" if pr_arg else str(github_metadata.get("issue") or "").strip())
    pr = pr_arg or ("" if issue_arg else str(github_metadata.get("pull_request") or "").strip())
    project_item = str(args.project_item or github_metadata.get("project_item") or "").strip()
    project_number = str(
        getattr(args, "github_project_number", None) or github_metadata.get("project_number") or ""
    ).strip()
    broker_repo = broker_repo_alias(root, args.repo_slug, getattr(args, "broker_repo", None))
    broker_command = getattr(args, "broker_command", None) or "mergeguez"
    sync_results: list[dict[str, Any]] = []

    if github_metadata:
        facts["github_surface.project_number"] = project_number or "unknown"
        facts["github_surface.issue"] = issue or "none"
        facts["github_surface.pull_request"] = pr or "none"
        facts["github_surface.project_item"] = project_item or "none"

    if getattr(args, "sync_github_project", False):
        facts["dry_run"] = "false"
        facts["broker_command"] = broker_command
        facts["broker_repo"] = broker_repo
        if not project_number:
            blockers.append("surface-sync --sync-github-project needs a ProjectV2 number")
            checks.append(_check("github_project_number", "blocked", "missing"))
        else:
            checks.append(_check("github_project_number", "passed", project_number))
        if project_item and not args.issue and not args.pr:
            checks.append(_check("github_project_sync", "passed", f"already recorded as {project_item}"))
        elif issue:
            result, error = add_project_content(
                broker_command=broker_command,
                broker_repo=broker_repo,
                content_kind="issue",
                project_number=project_number,
                content_number=issue,
                status=getattr(args, "github_project_status", None),
            )
            if error:
                blockers.append(error)
                checks.append(_check("github_project_issue_sync", "blocked", error))
            else:
                sync_results.append({"kind": "issue", **result})
                checks.append(_check("github_project_issue_sync", "passed", str(result.get("item_id", ""))))
        elif pr:
            result, error = add_project_content(
                broker_command=broker_command,
                broker_repo=broker_repo,
                content_kind="pr",
                project_number=project_number,
                content_number=pr,
                status=getattr(args, "github_project_status", None),
            )
            if error:
                blockers.append(error)
                checks.append(_check("github_project_pr_sync", "blocked", error))
            else:
                sync_results.append({"kind": "pr", **result})
                checks.append(_check("github_project_pr_sync", "passed", str(result.get("item_id", ""))))
        else:
            blockers.append("surface-sync --sync-github-project needs --issue, --pr, or recorded current_task content")
            checks.append(_check("github_project_content", "blocked", "missing issue/pr"))

        report = {
            "command": "surface-sync",
            "repo": status["repo"],
            "repo_slug": args.repo_slug,
            "task": args.task,
            "status": "blocked" if blockers else "synced",
            "facts": facts,
            "warnings": warnings,
            "blockers": blockers,
            "checks": checks + [_check("credential_boundary", "passed", "used host-side broker; no tokens in CLI output")],
            "planned_actions": planned,
            "sync_results": sync_results,
        }
        emit_report(report, args.json)
        return 1 if report["blockers"] else 0

    if needs_project_sync(github_metadata):
        warnings.append("GitHub Project item appears unsynced; rerun with --sync-github-project")
    report = _plan_report("surface-sync", args, facts, checks, blockers, warnings, planned)
    emit_report(report, args.json)
    return 1 if report["blockers"] else 0


def close_command(args: Namespace) -> int:
    status = collect_status(args.repo, args.base, args.repo_slug)
    facts = dict(status["facts"])
    blockers = list(status["blockers"])
    warnings = list(status["warnings"])
    checks: list[dict[str, str]] = []
    root = Path(status["repo"])
    github_surface = load_github_surface(root)
    github_metadata = dict(github_surface.get("metadata", {}))
    issue = str(args.issue or github_metadata.get("issue") or "").strip()
    project_item = str(args.project_item or github_metadata.get("project_item") or "").strip()
    broker_repo = broker_repo_alias(root, args.repo_slug, getattr(args, "broker_repo", None))
    broker_command = getattr(args, "broker_command", None) or "mergeguez"
    if not args.task:
        blockers.append("close needs --task")
    if not args.pr:
        blockers.append("close needs --pr")
    planned = [
        f"verify PR {args.pr or 'unknown'} is merged",
        f"close issue {issue or 'unknown'} if present",
        f"move Project item {project_item or 'unknown'} to Done if present",
        f"move Vibe task {args.vibe_task or 'unknown'} to done if present",
        "update .speculoos manifest/task metadata",
    ]
    checks.append(_check("close_plan", "blocked" if blockers else "planned", f"PR {args.pr or 'unknown'}"))

    if getattr(args, "sync_github_issue", False):
        facts["dry_run"] = "true" if getattr(args, "dry_run", False) else "false"
        facts["broker_command"] = broker_command
        facts["broker_repo"] = broker_repo
        facts["github_issue"] = issue or "none"
        state = str(getattr(args, "github_issue_state", None) or "closed").strip()
        state_reason = str(getattr(args, "github_issue_state_reason", None) or "").strip() or None
        if not issue:
            blockers.append("close --sync-github-issue needs --issue or recorded current_task issue")
            checks.append(_check("github_issue", "blocked", "missing"))
        else:
            checks.append(_check("github_issue", "passed", issue))
        if getattr(args, "dry_run", False):
            checks.append(_check("github_issue_update", "planned", "dry-run"))
        elif not blockers:
            result, error = update_issue(
                broker_command=broker_command,
                broker_repo=broker_repo,
                issue_number=issue,
                state=state,
                state_reason=state_reason,
            )
            if error:
                blockers.append(error)
                checks.append(_check("github_issue_update", "blocked", error))
            else:
                checks.append(_check("github_issue_update", "passed", str(result.get("html_url", ""))))
                report = {
                    "command": "close",
                    "repo": status["repo"],
                    "repo_slug": args.repo_slug,
                    "task": args.task,
                    "status": "blocked" if blockers else "synced",
                    "facts": facts,
                    "warnings": warnings,
                    "blockers": blockers,
                    "checks": checks
                    + [_check("credential_boundary", "passed", "used host-side broker; no tokens in CLI output")],
                    "planned_actions": planned,
                    "sync_results": [{"kind": "issue", **result}],
                }
                emit_report(report, args.json)
                return 1 if report["blockers"] else 0

        credential_detail = (
            "dry-run; host-side broker not called"
            if getattr(args, "dry_run", False)
            else "used host-side broker when not dry-run"
        )
        report = {
            "command": "close",
            "repo": status["repo"],
            "repo_slug": args.repo_slug,
            "task": args.task,
            "status": "blocked" if blockers else "ok",
            "facts": facts,
            "warnings": warnings,
            "blockers": blockers,
            "checks": checks + [_check("credential_boundary", "passed", credential_detail)],
            "planned_actions": planned,
            "sync_results": [],
        }
        emit_report(report, args.json)
        return 1 if report["blockers"] else 0

    report = _plan_report("close", args, facts, checks, blockers, warnings, planned)
    emit_report(report, args.json)
    return 1 if report["blockers"] else 0


def debrief_command(args: Namespace) -> int:
    status = collect_status(args.repo, args.base, args.repo_slug)
    facts = dict(status["facts"])
    blockers = list(status["blockers"])
    warnings = list(status["warnings"])
    if not args.task:
        blockers.append("debrief needs --task")
    today = date.today().isoformat()
    task = args.task or "unknown-task"
    facts["planned_debrief_path"] = f"memory/openclaw/{task}-{today}-debrief.md"
    planned = [
        "summarize scope and outcome",
        "record validation evidence",
        "record surface/Project/Vibe closure evidence",
        "record follow-up tasks",
    ]
    checks = [_check("debrief_plan", "blocked" if blockers else "planned", facts["planned_debrief_path"])]
    report = _plan_report("debrief", args, facts, checks, blockers, warnings, planned)
    emit_report(report, args.json)
    return 1 if report["blockers"] else 0


def release_plan_command(args: Namespace) -> int:
    status = collect_status(args.repo, args.base, args.repo_slug)
    facts = dict(status["facts"])
    blockers = list(status["blockers"])
    warnings = list(status["warnings"])
    if not args.release_tag:
        blockers.append("release-plan needs --release-tag")
    facts.update(
        {
            "release_tag": args.release_tag or "unknown",
            "release_source_branch": args.release_source_branch,
            "release_target_branch": args.release_target_branch,
            "previous_tag": args.previous_tag or "none",
            "version_policy": args.version_policy,
            "release_notes_source": args.release_notes_source,
        }
    )
    planned = [
        f"validate {args.release_source_branch} to {args.release_target_branch} diff",
        "verify release notes and version metadata",
        "open release PR after validation",
        "create annotated tag and GitHub Release after release PR merge",
    ]
    checks = [_check("release_plan", "blocked" if blockers else "planned", args.release_tag or "missing tag")]
    report = _plan_report("release-plan", args, facts, checks, blockers, warnings, planned)
    emit_report(report, args.json)
    return 1 if report["blockers"] else 0
