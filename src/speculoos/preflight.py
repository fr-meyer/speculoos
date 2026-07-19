"""Readiness checks for planned Speculoos tasks."""

from __future__ import annotations

from argparse import Namespace
from pathlib import Path
from typing import Any

from .delivery_policy_repo import collect_repo_delivery_policy
from .reporting import emit_report
from .status import collect_status
from .task_metadata import hydrate_preflight_inputs, load_task_metadata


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
    repo_root = Path(status["repo"])
    facts = dict(status["facts"])
    warnings = list(status["warnings"])
    blockers = list(status["blockers"])
    checks: list[dict[str, str]] = []

    task = args.task or "unknown"
    metadata = load_task_metadata(repo_root, args.task)
    blockers.extend(metadata.errors)
    if metadata.relative_path:
        facts["task_file"] = metadata.relative_path
    if metadata.errors:
        checks.append(
            {
                "name": "task_metadata",
                "status": "failed",
                "detail": "; ".join(metadata.errors)[:300],
            }
        )
    elif metadata.exists:
        checks.append({"name": "task_metadata", "status": "passed", "detail": metadata.relative_path or "loaded"})
    elif args.task:
        checks.append({"name": "task_metadata", "status": "skipped", "detail": "no existing task file"})

    hydrated, sources = hydrate_preflight_inputs(
        metadata.payload if not metadata.errors else {},
        branch=args.branch,
        title=args.title,
        summary=args.summary,
        acceptance=args.acceptance,
        write_paths=args.write_paths,
        validations=args.validations,
        executor=args.executor,
        branch_plan=args.branch_plan,
        private_data_scan=args.private_data_scan,
        publish_authority=args.publish_authority,
    )
    branch = hydrated["branch"] or (f"speculoos/{task}" if task != "unknown" else "unknown")
    if not metadata.errors and (metadata.payload or args.task):
        effective_task = dict(metadata.payload)
        effective_task.update(
            {
                "branch": branch,
                "base_branch": args.base,
                "summary": hydrated["summary"],
                "acceptance": hydrated["acceptance"],
                "branch_plan": hydrated["branch_plan"],
                "publish_authority": hydrated["publish_authority"],
            }
        )
        delivery = collect_repo_delivery_policy(
            repo_root,
            effective_task,
            base_ref=args.base,
            head_ref=branch,
        )
        blockers.extend(delivery["blockers"])
        warnings.extend(delivery["warnings"])
        checks.extend(delivery["checks"])
        facts.update(delivery["facts"])
    hydrated_fields = sorted(name for name, source in sources.items() if source == "task_metadata")
    facts.update(
        {
            "task": task,
            "planned_branch": branch,
            "acceptance_count": str(len(hydrated["acceptance"] or [])),
            "write_path_count": str(len(hydrated["write_paths"] or [])),
            "validation_count": str(len(hydrated["validations"] or [])),
            "task_metadata": "loaded" if metadata.exists and not metadata.errors else "not_loaded",
            "task_hydrated_fields": ",".join(hydrated_fields) or "none",
        }
    )
    for name, source in sources.items():
        facts[f"input_source.{name}"] = source

    required = {
        "task": args.task,
        "title": hydrated["title"],
        "summary": hydrated["summary"],
        "acceptance": hydrated["acceptance"],
        "write_path": hydrated["write_paths"],
        "validation": hydrated["validations"],
        "executor": hydrated["executor"],
        "branch_plan": hydrated["branch_plan"],
        "private_data_scan": hydrated["private_data_scan"],
        "publish_authority": hydrated["publish_authority"],
    }
    for name, value in required.items():
        if _missing(value):
            blockers.append(f"missing --{name.replace('_', '-')}")

    if facts.get("worktree") == "dirty":
        blockers.append("worktree must be clean before starting a task")

    if blockers:
        checks.insert(0, {"name": "preflight_ready", "status": "blocked", "detail": f"{len(blockers)} blocker(s)"})
    else:
        checks.insert(0, {"name": "preflight_ready", "status": "passed", "detail": branch})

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
