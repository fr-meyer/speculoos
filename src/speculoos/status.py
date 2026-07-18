"""Local status reporting for Speculoos repositories."""

from __future__ import annotations

import json
import shutil
import subprocess
from argparse import Namespace
from pathlib import Path
from typing import Any

from .git_safety import GitContext, discover_git_context, run_git

SPECULOOS_FILES = (
    ".speculoos/goal.md",
    ".speculoos/manifest.yaml",
    ".speculoos/surfaces/github.yaml",
    ".speculoos/surfaces/vibe-kanban.yaml",
)

TOOLS = ("git", "ruby", "python3")


def _git(context: GitContext, *args: str, check: bool = False) -> subprocess.CompletedProcess[str]:
    return run_git(
        context,
        *args,
        check=check,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def _git_text(context: GitContext, *args: str) -> str | None:
    result = _git(context, *args)
    if result.returncode != 0:
        return None
    return result.stdout.strip()


def collect_status(repo: str | Path = ".", base: str = "dev", repo_slug: str | None = None) -> dict[str, Any]:
    requested_repo = Path(repo)
    context, repo_error = discover_git_context(requested_repo)
    root = context.root if context is not None else requested_repo.resolve()

    facts: dict[str, str] = {
        "repo": str(requested_repo),
        "repo_root": str(root),
        "base_branch": base,
    }
    if repo_slug:
        facts["repo_slug"] = repo_slug

    warnings: list[str] = []
    blockers: list[str] = []
    if repo_error:
        blockers.append(repo_error)
    else:
        assert context is not None
        branch = _git_text(context, "rev-parse", "--abbrev-ref", "HEAD") or "unknown"
        head = _git_text(context, "rev-parse", "--short", "HEAD") or "unknown"
        upstream = _git_text(context, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
        dirty = bool(_git_text(context, "status", "--porcelain"))
        base_local = _git(context, "show-ref", "--verify", "--quiet", f"refs/heads/{base}").returncode == 0
        base_remote = _git(context, "show-ref", "--verify", "--quiet", f"refs/remotes/origin/{base}").returncode == 0

        facts.update(
            {
                "branch": branch,
                "head": head,
                "worktree": "dirty" if dirty else "clean",
                "base_branch_present": "true" if base_local or base_remote else "false",
            }
        )
        if upstream:
            facts["upstream"] = upstream
            counts = _git_text(context, "rev-list", "--left-right", "--count", "HEAD...@{u}")
            if counts:
                ahead, behind = counts.split()
                facts["ahead"] = ahead
                facts["behind"] = behind
        else:
            warnings.append("current branch has no upstream")

        if dirty:
            warnings.append("worktree is dirty")
        if not base_local and not base_remote:
            warnings.append(f"base branch {base} not found locally or under origin")

        for relative in SPECULOOS_FILES:
            facts[relative] = "present" if (root / relative).exists() else "missing"

    for tool in TOOLS:
        facts[f"tool.{tool}"] = "present" if shutil.which(tool) else "missing"

    return {
        "command": "status",
        "repo": str(root),
        "repo_slug": repo_slug,
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": [],
    }


def _print_text(report: dict[str, Any]) -> None:
    print(f"status: {report['status']}")
    print(f"repo: {report['repo']}")
    for key in sorted(report["facts"]):
        print(f"{key}: {report['facts'][key]}")
    for warning in report["warnings"]:
        print(f"warning: {warning}")
    for blocker in report["blockers"]:
        print(f"blocker: {blocker}")


def status_command(args: Namespace) -> int:
    report = collect_status(args.repo, args.base, args.repo_slug)
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        _print_text(report)
    return 1 if report["blockers"] else 0
