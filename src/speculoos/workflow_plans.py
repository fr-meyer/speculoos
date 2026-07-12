"""No-write workflow-command and parallel-execution planning commands."""

from __future__ import annotations

import re
import json
import subprocess
from argparse import Namespace
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from .reporting import emit_report
from .status import collect_status

SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$")
ENCHAINEMENTS_MODES = (
    "planning",
    "review",
    "implementation_handoff",
    "validation",
    "release",
)
MANEGE_CONFLICT_POLICIES = ("isolate-and-compare", "stop-on-overlap", "serialize")
SAFE_BRANCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,180}$")


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def _positive_int(value: object) -> int | None:
    try:
        parsed = int(str(value))
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _safe_id(value: str) -> bool:
    return bool(SAFE_ID_RE.fullmatch(value)) and ".." not in value and not value.startswith("-")


def _safe_branch(value: str) -> bool:
    return (
        bool(SAFE_BRANCH_RE.fullmatch(value))
        and ".." not in value
        and "//" not in value
        and "@{" not in value
        and not value.startswith(("-", "/", "."))
        and not value.endswith(("/", ".", ".lock"))
    )


def _validate_safe_id(value: str, label: str, blockers: list[str]) -> None:
    if not value:
        blockers.append(f"{label} is required")
    elif not _safe_id(value):
        blockers.append(f"{label} must be a safe identifier")


def _validate_relative_path(value: str, label: str, blockers: list[str], *, allow_repo_parent: bool = False) -> None:
    path = PurePosixPath(value)
    repo_parent_path = allow_repo_parent and value.startswith("../") and "/../" not in value[3:]
    if (
        not value
        or path.is_absolute()
        or value == ".."
        or (value.startswith("../") and not repo_parent_path)
        or "/../" in value
        or "\\" in value
        or "://" in value
        or re.match(r"^[A-Za-z]:", value)
    ):
        blockers.append(f"{label} must stay relative and repo-safe")


def _block_duplicates(values: list[str], label: str, blockers: list[str]) -> None:
    seen: set[str] = set()
    duplicates: set[str] = set()
    for value in values:
        if value in seen:
            duplicates.add(value)
        seen.add(value)
    for value in sorted(duplicates):
        blockers.append(f"duplicate {label}: {value}")


def _base_report(args: Namespace, command: str) -> tuple[dict[str, Any], dict[str, str], list[str], list[str], list[dict[str, str]]]:
    status = collect_status(args.repo, args.base, args.repo_slug)
    facts = dict(status["facts"])
    warnings = list(status["warnings"])
    blockers = list(status["blockers"])
    checks = list(status["checks"])
    report = {
        "command": command,
        "repo": status["repo"],
        "repo_slug": status["repo_slug"],
        "task": _text(getattr(args, "task", None)) or None,
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
    }
    return report, facts, warnings, blockers, checks


def _parse_argument_hints(values: list[str], blockers: list[str]) -> list[dict[str, str]]:
    hints: list[dict[str, str]] = []
    for index, value in enumerate(values, start=1):
        if "=" in value:
            name, description = value.split("=", 1)
        else:
            name, description = value, ""
        name = name.strip()
        description = description.strip()
        if not _safe_id(name):
            blockers.append(f"argument[{index}] must start with a safe name")
            continue
        hints.append({"name": name, "description": description})
    return hints


def _enchainements_plan(args: Namespace) -> int:
    report, facts, warnings, blockers, checks = _base_report(args, "enchainements plan")

    command_name = _text(getattr(args, "command_name", None))
    workflow_id = _text(getattr(args, "workflow_id", None)) or command_name or _text(getattr(args, "task", None))
    mode = _text(getattr(args, "mode", None)) or "planning"
    steps = _list(getattr(args, "step", []))
    next_steps = _list(getattr(args, "next_step", []))
    output_artifact = _text(getattr(args, "output_artifact", None)) or "croquis"
    boussole_profile = _text(getattr(args, "boussole_profile", None)) or "balanced"
    requires_human_approval = bool(getattr(args, "requires_human_approval", False))

    _validate_safe_id(command_name, "--command-name", blockers)
    _validate_safe_id(workflow_id, "--workflow-id", blockers)
    _validate_safe_id(output_artifact, "--output-artifact", blockers)
    _validate_safe_id(boussole_profile.replace("/", "-"), "--boussole-profile", blockers)
    if not steps:
        blockers.append("enchainements plan needs at least one --step")
    arguments = _parse_argument_hints(_list(getattr(args, "argument", [])), blockers)

    checks.append(_check("enchainements_command_file", "passed" if command_name and workflow_id else "blocked", "no-write proposal"))
    checks.append(_check("enchainements_steps", "passed" if steps else "blocked", str(len(steps))))

    layout_root = f".speculoos/enchainements/{workflow_id}" if workflow_id else ".speculoos/enchainements/<workflow-id>"
    proposal = {
        "schema_version": "0.1",
        "kind": "enchainements_workflow_proposal",
        "workflow_id": workflow_id or None,
        "command_name": command_name or None,
        "mode": mode,
        "layout": {
            "workflow": f"{layout_root}/workflow.yaml",
            "command": f"{layout_root}/commands/{command_name or '<command-name>'}.md",
        },
        "arguments": arguments,
        "steps": steps,
        "next_step_suggestions": next_steps,
        "default_boussole_profile": boussole_profile,
        "output_artifact": output_artifact,
        "safety_policy": {
            "no_write_by_default": True,
            "requires_human_approval": requires_human_approval,
            "allowed_modes": list(ENCHAINEMENTS_MODES),
        },
        "non_goals": [
            "no workflow file write",
            "no executor run",
            "no branch, PR, merge, release, credential, or ruleset mutation",
        ],
    }

    facts["enchainements_command_name"] = command_name or "missing"
    facts["enchainements_mode"] = mode
    report.update(
        {
            "status": "blocked" if blockers else "ok",
            "write_boundary": {"writes": False, "external_calls": False},
            "proposal": proposal,
        }
    )
    emit_report(report, bool(getattr(args, "json", False)))
    return 1 if blockers else 0


def _parse_lane(value: str, branch_prefix: str, index: int, blockers: list[str]) -> dict[str, Any] | None:
    parts = [part.strip() for part in value.split(":")]
    lane_id = parts[0] if parts else ""
    if not _safe_id(lane_id):
        blockers.append(f"lane[{index}] must start with a safe lane id")
        return None
    task = parts[1] if len(parts) > 1 and parts[1] else lane_id
    branch = parts[2] if len(parts) > 2 and parts[2] else f"{branch_prefix}/{lane_id}"
    if not _safe_id(task):
        blockers.append(f"lane[{index}] task must be a safe identifier")
    if not _safe_branch(branch):
        blockers.append(f"lane[{index}] branch must be a safe branch-like value")
    return {"id": lane_id, "task": task, "branch": branch}


def _collect_manege_plan(args: Namespace, command: str) -> tuple[dict[str, Any], dict[str, str], list[str], list[str], list[dict[str, str]], dict[str, Any]]:
    report, facts, warnings, blockers, checks = _base_report(args, command)
    lane_values = _list(getattr(args, "lane", []))
    max_parallel = _positive_int(getattr(args, "max_parallel", None))
    branch_prefix = _text(getattr(args, "branch_prefix", None)) or "speculoos/manege"
    conflict_policy = _text(getattr(args, "conflict_policy", None)) or "isolate-and-compare"
    worktree_root = _text(getattr(args, "worktree_root", None)) or "../worktrees"
    budget_profile = _text(getattr(args, "budget_profile", None)) or "balanced"
    allow_dirty_source = bool(getattr(args, "allow_dirty_source", False))

    if max_parallel is None:
        blockers.append(f"{command} needs positive --max-parallel")
    _validate_safe_id(branch_prefix.replace("/", "-"), "--branch-prefix", blockers)
    _validate_safe_id(budget_profile.replace("/", "-"), "--budget-profile", blockers)
    _validate_relative_path(worktree_root, "--worktree-root", blockers, allow_repo_parent=True)
    if conflict_policy not in MANEGE_CONFLICT_POLICIES:
        blockers.append("--conflict-policy must be supported")
    if not lane_values:
        blockers.append(f"{command} needs at least one --lane")

    lanes = [
        lane
        for index, lane_value in enumerate(lane_values, start=1)
        if (lane := _parse_lane(lane_value, branch_prefix, index, blockers)) is not None
    ]
    if max_parallel is not None and lanes and max_parallel > len(lanes):
        warnings.append("max_parallel exceeds lane count; effective parallelism is lane count")

    source_dirty = facts.get("worktree") == "dirty"
    if source_dirty and not allow_dirty_source:
        blockers.append(f"{command} refuses dirty source worktree unless --allow-dirty-source is set")

    worktrees = [
        {
            **lane,
            "worktree_path": f"{worktree_root.rstrip('/')}/{lane['id']}",
            "evidence_dir": f".speculoos/manege/{lane['id']}/evidence",
        }
        for lane in lanes
    ]
    _block_duplicates([lane["id"] for lane in lanes], "lane id", blockers)
    _block_duplicates([lane["branch"] for lane in lanes], "lane branch", blockers)
    _block_duplicates([lane["worktree_path"] for lane in worktrees], "worktree path", blockers)
    checks.append(_check("manege_lane_count", "passed" if lanes else "blocked", str(len(lanes))))
    checks.append(_check("manege_parallelism", "passed" if max_parallel is not None else "blocked", str(max_parallel or "missing")))
    checks.append(_check("manege_dirty_source", "blocked" if source_dirty and not allow_dirty_source else "passed", facts.get("worktree", "unknown")))

    proposal = {
        "schema_version": "0.1",
        "kind": "manege_parallel_plan",
        "lanes": worktrees,
        "max_parallel": max_parallel,
        "effective_parallelism": min(max_parallel or 0, len(lanes)) if lanes and max_parallel else 0,
        "conflict_policy": conflict_policy,
        "budget_profile": budget_profile,
        "merge_sequence": {
            "strategy": "review-each-lane-before-integration",
            "base_branch": _text(getattr(args, "base", None)) or "dev",
            "rebase_policy": "controlled-after-evidence",
            "stop_on_conflict": conflict_policy in {"stop-on-overlap", "serialize"},
        },
        "evidence_requirements": [
            "per-lane validation output",
            "per-lane changed-files summary",
            "cross-lane overlap report",
            "fresh exact-head review after each accepted lane",
        ],
        "non_goals": [
            "no worktree creation",
            "no executor spawn",
            "no branch push",
            "no PR, merge, release, credential, or ruleset mutation",
        ],
    }

    facts["manege_lane_count"] = str(len(lanes))
    facts["manege_conflict_policy"] = conflict_policy
    return report, facts, warnings, blockers, checks, proposal


def _manege_plan(args: Namespace) -> int:
    report, _facts, _warnings, blockers, _checks, proposal = _collect_manege_plan(args, "manege plan")
    report.update(
        {
            "status": "blocked" if blockers else "ok",
            "write_boundary": {"writes": False, "external_calls": False, "worktrees_created": False},
            "proposal": proposal,
        }
    )
    emit_report(report, bool(getattr(args, "json", False)))
    return 1 if blockers else 0


def _git_output(repo_root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo_root), *args],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    return result.stdout.strip()


def _git_ref_exists(repo_root: Path, ref: str) -> bool:
    result = subprocess.run(
        ["git", "-C", str(repo_root), "rev-parse", "--verify", "--quiet", ref],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    return result.returncode == 0


def _worktree_manifest(
    *,
    lane: dict[str, Any],
    base_branch: str,
    base_head_sha: str,
    task: str | None,
    conflict_policy: str,
    budget_profile: str,
) -> dict[str, Any]:
    return {
        "schema_version": "0.1",
        "kind": "manege_lane_manifest",
        "lane": {
            "id": lane["id"],
            "task": lane["task"],
            "branch": lane["branch"],
        },
        "base": {
            "branch": base_branch,
            "head_sha": base_head_sha,
        },
        "task": task,
        "worktree_path": lane["worktree_path"],
        "evidence_dir": lane["evidence_dir"],
        "conflict_policy": conflict_policy,
        "budget_profile": budget_profile,
        "status": "prepared",
        "executor_status": "not_started",
        "prepared_at": datetime.now(UTC).replace(microsecond=0).isoformat(),
        "safety_boundary": {
            "worktree_created": True,
            "executor_spawned": False,
            "branch_pushed": False,
            "pull_request_opened": False,
            "merge_performed": False,
            "provider_call_performed": False,
        },
    }


def _manege_apply(args: Namespace) -> int:
    report, facts, warnings, blockers, checks, proposal = _collect_manege_plan(args, "manege apply")
    proposal["kind"] = "manege_parallel_apply"
    proposal["non_goals"] = [
        "no executor spawn",
        "no branch push",
        "no PR, merge, release, credential, or ruleset mutation",
    ]
    repo_root = Path(report["repo"])
    confirm_apply = bool(getattr(args, "confirm_apply", False))
    dry_run = bool(getattr(args, "dry_run", False)) or not confirm_apply
    if confirm_apply and getattr(args, "dry_run", False):
        warnings.append("--dry-run was supplied with --confirm-apply; no writes will be performed")

    lanes = proposal["lanes"]
    base_branch = _text(getattr(args, "base", None)) or "dev"
    base_head_sha = ""
    if not blockers:
        try:
            base_head_sha = _git_output(repo_root, "rev-parse", base_branch)
        except subprocess.CalledProcessError:
            blockers.append(f"base branch {base_branch!r} is not resolvable")
    for lane in lanes:
        worktree_path = repo_root / lane["worktree_path"]
        if worktree_path.exists():
            blockers.append(f"lane {lane['id']} worktree path already exists")
        if _git_ref_exists(repo_root, f"refs/heads/{lane['branch']}"):
            blockers.append(f"lane {lane['id']} branch already exists")

    planned_worktrees = [
        {
            "lane": lane["id"],
            "task": lane["task"],
            "branch": lane["branch"],
            "worktree_path": lane["worktree_path"],
            "manifest": f"{lane['worktree_path'].rstrip('/')}/{lane['evidence_dir'].rstrip('/')}/lane-manifest.json",
        }
        for lane in lanes
    ]
    checks.append(_check("manege_apply_write_gate", "passed" if confirm_apply else "info", "--confirm-apply" if confirm_apply else "dry-run by default"))
    checks.append(_check("manege_apply_base_ref", "passed" if base_head_sha else "blocked", base_branch))

    applied: list[dict[str, str]] = []
    if not blockers and not dry_run:
        for lane in lanes:
            subprocess.run(
                ["git", "-C", str(repo_root), "worktree", "add", "-b", lane["branch"], lane["worktree_path"], base_branch],
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            lane_root = repo_root / lane["worktree_path"]
            manifest_path = lane_root / lane["evidence_dir"] / "lane-manifest.json"
            manifest_path.parent.mkdir(parents=True, exist_ok=True)
            manifest = _worktree_manifest(
                lane=lane,
                base_branch=base_branch,
                base_head_sha=base_head_sha,
                task=report["task"],
                conflict_policy=proposal["conflict_policy"],
                budget_profile=proposal["budget_profile"],
            )
            manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            applied.append(
                {
                    "lane": lane["id"],
                    "branch": lane["branch"],
                    "worktree_path": lane["worktree_path"],
                    "manifest": f"{lane['worktree_path'].rstrip('/')}/{lane['evidence_dir'].rstrip('/')}/lane-manifest.json",
                }
            )

    report.update(
        {
            "status": "blocked" if blockers else "planned" if dry_run else "applied",
            "dry_run": dry_run,
            "write_boundary": {
                "writes": bool(applied),
                "worktrees_created": bool(applied),
                "executor_spawned": False,
                "branch_pushed": False,
                "pull_request_opened": False,
                "merge_performed": False,
                "release_performed": False,
                "external_calls": False,
            },
            "proposal": proposal,
            "planned_worktrees": planned_worktrees,
            "applied_worktrees": applied,
        }
    )
    facts["manege_apply_dry_run"] = "true" if dry_run else "false"
    emit_report(report, bool(getattr(args, "json", False)))
    return 1 if blockers else 0


def enchainements_command(args: Namespace) -> int:
    if getattr(args, "enchainements_command", None) == "plan":
        return _enchainements_plan(args)
    return _enchainements_plan(args)


def manege_command(args: Namespace) -> int:
    if getattr(args, "manege_command", None) == "plan":
        return _manege_plan(args)
    if getattr(args, "manege_command", None) == "apply":
        return _manege_apply(args)
    return _manege_plan(args)
