"""Dry-run workflow planners."""

from __future__ import annotations

from argparse import Namespace
from datetime import date
from pathlib import Path
from typing import Any

from .preflight import collect_preflight
from .reporting import emit_report
from .status import collect_status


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
    report = _plan_report("surface-sync", args, facts, checks, blockers, warnings, planned)
    emit_report(report, args.json)
    return 1 if report["blockers"] else 0


def close_command(args: Namespace) -> int:
    status = collect_status(args.repo, args.base, args.repo_slug)
    facts = dict(status["facts"])
    blockers = list(status["blockers"])
    warnings = list(status["warnings"])
    checks: list[dict[str, str]] = []
    if not args.task:
        blockers.append("close needs --task")
    if not args.pr:
        blockers.append("close needs --pr")
    planned = [
        f"verify PR {args.pr or 'unknown'} is merged",
        f"close issue {args.issue or 'unknown'} if present",
        f"move Project item {args.project_item or 'unknown'} to Done if present",
        f"move Vibe task {args.vibe_task or 'unknown'} to done if present",
        "update .speculoos manifest/task metadata",
    ]
    checks.append(_check("close_plan", "blocked" if blockers else "planned", f"PR {args.pr or 'unknown'}"))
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
