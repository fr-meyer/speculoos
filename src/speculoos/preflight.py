"""Readiness checks for planned Speculoos tasks."""

from __future__ import annotations

from argparse import Namespace
from pathlib import Path
from typing import Any

from .reporting import emit_report
from .status import collect_status


def _missing(value: object) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, list):
        return len(value) == 0
    return False


def collect_preflight(args: Namespace) -> dict[str, Any]:
    status = collect_status(args.repo, args.base, args.repo_slug)
    facts = dict(status["facts"])
    warnings = list(status["warnings"])
    blockers = list(status["blockers"])
    checks: list[dict[str, str]] = []

    task = args.task or "unknown"
    branch = args.branch or (f"speculoos/{task}" if task != "unknown" else "unknown")
    facts.update(
        {
            "task": task,
            "planned_branch": branch,
            "acceptance_count": str(len(args.acceptance)),
            "write_path_count": str(len(args.write_paths)),
            "validation_count": str(len(args.validations)),
        }
    )

    required = {
        "task": args.task,
        "title": args.title,
        "summary": args.summary,
        "acceptance": args.acceptance,
        "write_path": args.write_paths,
        "validation": args.validations,
        "executor": args.executor,
        "branch_plan": args.branch_plan,
        "private_data_scan": args.private_data_scan,
        "publish_authority": args.publish_authority,
    }
    for name, value in required.items():
        if _missing(value):
            blockers.append(f"missing --{name.replace('_', '-')}")

    repo_root = Path(status["repo"])
    if facts.get("worktree") == "dirty":
        blockers.append("worktree must be clean before starting a task")

    task_path = repo_root / ".speculoos" / "tasks" / f"{task}.yaml"
    if task != "unknown" and task_path.exists():
        warnings.append(f"task metadata already exists: {task_path.relative_to(repo_root)}")

    if blockers:
        checks.append({"name": "preflight_ready", "status": "blocked", "detail": f"{len(blockers)} blocker(s)"})
    else:
        checks.append({"name": "preflight_ready", "status": "passed", "detail": branch})

    return {
        "command": "preflight",
        "repo": status["repo"],
        "repo_slug": args.repo_slug,
        "task": task,
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
    }


def preflight_command(args: Namespace) -> int:
    report = collect_preflight(args)
    emit_report(report, args.json)
    return 1 if report["blockers"] else 0
