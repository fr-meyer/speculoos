"""No-write workflow-command and parallel-execution planning commands."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import secrets
import subprocess
import time
from argparse import Namespace
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from .auto_merge_execute import collect_auto_merge_execute
from .branch_cleanup_execute import collect_branch_cleanup_execute
from .compagnonnage import collect_compagnonnage_detect, collect_compagnonnage_resolve
from .merge_plan import collect_merge_plan
from .reporting import emit_report
from .runtime_gate import collect_runtime_gate_check
from .role_models import (
    attest_cursor_stream_model,
    binding_sha256,
    canonical_role_bindings,
    capture_cursor_stream_invocation_session,
    load_cursor_catalog_evidence,
    sanitize_binding,
    validate_committed_role_contract,
    validate_cursor_catalog_evidence,
    validate_role_binding,
)
from .status import collect_status
from .tmux_runtime import launch_tmux

SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$")
SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$")
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
ENCHAINEMENTS_MODES = (
    "planning",
    "review",
    "implementation_handoff",
    "validation",
    "release",
)
MANEGE_CONFLICT_POLICIES = ("isolate-and-compare", "stop-on-overlap", "serialize")
MANEGE_RUNTIME_BACKENDS = ("cursor-composer", "codex-openclaw")
MANEGE_WORKER_RESULTS = ("completed", "blocked", "cancelled")
MANEGE_WORKER_REGISTRY_FLOW_STATES = ("active_session", "handoff_required", "admission_ready", "completed", "blocked")
MANEGE_SESSION_ACTIONS = ("create", "attach", "running", "complete", "fail", "cancel", "timeout", "list")
MANEGE_SESSION_STATES = ("created", "attached", "running", "completed", "failed", "cancelled", "timeout")
MANEGE_SESSION_TERMINAL_STATES = ("completed", "failed", "cancelled", "timeout")
MANEGE_SESSION_ACTION_STATES = {
    "create": "created",
    "attach": "attached",
    "running": "running",
    "complete": "completed",
    "fail": "failed",
    "cancel": "cancelled",
    "timeout": "timeout",
}
MANEGE_SESSION_PREVIOUS_STATES = {
    "create": (),
    "attach": ("created", "attached", "running"),
    "running": ("created", "attached", "running"),
    "complete": ("created", "attached", "running"),
    "fail": ("created", "attached", "running"),
    "cancel": ("created", "attached", "running"),
    "timeout": ("created", "attached", "running"),
}
MANEGE_SESSION_REASON_REQUIRED_ACTIONS = ("fail", "cancel", "timeout")
MANEGE_SESSION_REASON_REQUIRED_STATES = ("failed", "cancelled", "timeout")
MANEGE_RUNTIME_PROFILE_LAUNCHER_CONTRACT = "speculoos-runtime-profile-v1"
DEFAULT_MANEGE_RUNTIME_PROFILE_RUNNER = "speculoos-runtime-profile"
MANEGE_RUNTIME_ADAPTER_CONTRACTS: dict[str, dict[str, Any]] = {
    "cursor-composer": {
        "key": "cursor-composer",
        "input_kind": "manege_compagnon_launch_evidence",
        "output_kind": "manege_runtime_worker_output_evidence",
        "mode": "evidence_only_private_runtime",
        "supported_compagnons": ["cursor-composer"],
        "requires_private_output_ref": True,
        "committed_command_material": False,
        "speculoos_executes_backend": False,
        "operator_runtime_required": True,
    },
    "codex-openclaw": {
        "key": "codex-openclaw",
        "input_kind": "manege_compagnon_launch_evidence",
        "output_kind": "manege_runtime_worker_output_evidence",
        "mode": "evidence_only_private_runtime",
        "supported_compagnons": ["codex-handoff"],
        "requires_private_output_ref": True,
        "committed_command_material": False,
        "speculoos_executes_backend": False,
        "operator_runtime_required": True,
    },
}
MANEGE_RUNTIME_COMMAND_PROFILE_CONTRACTS: dict[str, dict[str, Any]] = {
    "cursor-composer": {
        "key": "cursor-composer",
        "backend": "cursor-composer",
        "launcher_contract": MANEGE_RUNTIME_PROFILE_LAUNCHER_CONTRACT,
        "supported_compagnons": ["cursor-composer"],
        "default_command_ref_suffix": "cursor-composer-command",
        "default_output_ref_suffix": "cursor-composer-output",
        "committed_generated_argv": False,
        "committed_runner_path": False,
    },
    "codex-openclaw": {
        "key": "codex-openclaw",
        "backend": "codex-openclaw",
        "launcher_contract": MANEGE_RUNTIME_PROFILE_LAUNCHER_CONTRACT,
        "supported_compagnons": ["codex-handoff"],
        "default_command_ref_suffix": "codex-openclaw-command",
        "default_output_ref_suffix": "codex-openclaw-output",
        "committed_generated_argv": False,
        "committed_runner_path": False,
    },
}
MANEGE_RUNTIME_COMMAND_PROFILES = tuple(MANEGE_RUNTIME_COMMAND_PROFILE_CONTRACTS)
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


def _truncate(value: str, max_bytes: int) -> str:
    data = value.encode("utf-8", errors="replace")
    if len(data) <= max_bytes:
        return value
    return data[:max_bytes].decode("utf-8", errors="replace") + "\n[truncated]"


def _load_json_mapping(path: Path, label: str, blockers: list[str]) -> dict[str, Any] | None:
    if not path.exists():
        blockers.append(f"missing {label}")
        return None
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        blockers.append(f"invalid {label}: {exc}")
        return None
    if not isinstance(loaded, dict):
        blockers.append(f"{label} must contain a mapping")
        return None
    return loaded


def _lane_manifest_path(repo_root: Path, raw: str, blockers: list[str]) -> Path | None:
    blocker_count = len(blockers)
    _validate_relative_path(raw, "--lane-manifest", blockers, allow_repo_parent=True)
    if len(blockers) != blocker_count:
        return None
    return repo_root / raw


def _worktree_root_from_manifest_path(path: Path, blockers: list[str]) -> Path | None:
    parts = path.parts
    if ".speculoos" not in parts:
        blockers.append("--lane-manifest must live under a lane .speculoos directory")
        return None
    index = parts.index(".speculoos")
    return Path(*parts[:index])


def _lane_run_evidence_display(raw_manifest: str, run_id: str, lane_id: str) -> str:
    if "/.speculoos/" in raw_manifest:
        worktree_prefix = raw_manifest.split("/.speculoos/", 1)[0]
    else:
        worktree_prefix = "<lane-worktree>"
    return f"{worktree_prefix.rstrip('/')}/.speculoos/manege/{lane_id or '<lane>'}/evidence/run-{run_id}.json"


def _lane_handoff_evidence_display(raw_manifest: str, handoff_id: str, lane_id: str) -> str:
    if "/.speculoos/" in raw_manifest:
        worktree_prefix = raw_manifest.split("/.speculoos/", 1)[0]
    else:
        worktree_prefix = "<lane-worktree>"
    return f"{worktree_prefix.rstrip('/')}/.speculoos/manege/{lane_id or '<lane>'}/evidence/handoff-{handoff_id}.json"


def _lane_launch_evidence_display(raw_handoff: str, launch_id: str) -> str:
    path = PurePosixPath(raw_handoff)
    return str(path.with_name(f"launch-{launch_id}.json"))


def _lane_worker_output_evidence_display(raw_launch: str, worker_id: str) -> str:
    path = PurePosixPath(raw_launch)
    return str(path.with_name(f"worker-{worker_id}.json"))


def _lane_runtime_invoke_evidence_display(raw_launch: str, invoke_id: str) -> str:
    path = PurePosixPath(raw_launch)
    return str(path.with_name(f"invoke-{invoke_id}.json"))


def _lane_session_ref_evidence_display(raw_launch: str, session_id: str) -> str:
    path = PurePosixPath(raw_launch)
    return str(path.with_name(f"session-{session_id}.json"))


def _lane_worker_registry_evidence_display(raw_anchor: str, registry_id: str) -> str:
    path = PurePosixPath(raw_anchor)
    return str(path.with_name(f"worker-registry-{registry_id}.json"))


def _lane_admitted_worker_run_evidence_display(raw_worker: str, admission_id: str) -> str:
    path = PurePosixPath(raw_worker)
    return str(path.with_name(f"run-{admission_id}.json"))


def _lane_run_evidence_path(repo_root: Path, raw: str, blockers: list[str]) -> Path | None:
    blocker_count = len(blockers)
    _validate_relative_path(raw, "--run-evidence", blockers, allow_repo_parent=True)
    if len(blockers) != blocker_count:
        return None
    path = repo_root / raw
    parts = path.parts
    speculoos_index = parts.index(".speculoos") if ".speculoos" in parts else -1
    if (
        speculoos_index < 0
        or len(parts) <= speculoos_index + 4
        or parts[speculoos_index + 1] != "manege"
        or parts[speculoos_index + 3] != "evidence"
        or path.suffix != ".json"
        or not path.name.startswith("run-")
    ):
        blockers.append("--run-evidence must point to a Manège run-<id>.json file")
        return None
    return path


def _lane_handoff_evidence_path(repo_root: Path, raw: str, blockers: list[str]) -> Path | None:
    blocker_count = len(blockers)
    _validate_relative_path(raw, "--handoff-evidence", blockers, allow_repo_parent=True)
    if len(blockers) != blocker_count:
        return None
    path = repo_root / raw
    parts = path.parts
    speculoos_index = parts.index(".speculoos") if ".speculoos" in parts else -1
    if (
        speculoos_index < 0
        or len(parts) <= speculoos_index + 4
        or parts[speculoos_index + 1] != "manege"
        or parts[speculoos_index + 3] != "evidence"
        or path.suffix != ".json"
        or not path.name.startswith("handoff-")
    ):
        blockers.append("--handoff-evidence must point to a Manège handoff-<id>.json file")
        return None
    return path


def _lane_launch_evidence_path(repo_root: Path, raw: str, blockers: list[str]) -> Path | None:
    blocker_count = len(blockers)
    _validate_relative_path(raw, "--launch-evidence", blockers, allow_repo_parent=True)
    if len(blockers) != blocker_count:
        return None
    path = repo_root / raw
    parts = path.parts
    speculoos_index = parts.index(".speculoos") if ".speculoos" in parts else -1
    if (
        speculoos_index < 0
        or len(parts) <= speculoos_index + 4
        or parts[speculoos_index + 1] != "manege"
        or parts[speculoos_index + 3] != "evidence"
        or path.suffix != ".json"
        or not path.name.startswith("launch-")
    ):
        blockers.append("--launch-evidence must point to a Manège launch-<id>.json file")
        return None
    return path


def _lane_runtime_invoke_evidence_path(repo_root: Path, raw: str, blockers: list[str]) -> Path | None:
    """Resolve only repository-local Manège invoke evidence (never operator paths)."""
    blocker_count = len(blockers)
    _validate_relative_path(raw, "--runtime-invocation-evidence", blockers, allow_repo_parent=True)
    if len(blockers) != blocker_count:
        return None
    path = repo_root / raw
    parts = path.parts
    speculoos_index = parts.index(".speculoos") if ".speculoos" in parts else -1
    if (
        speculoos_index < 0 or len(parts) <= speculoos_index + 4
        or parts[speculoos_index + 1] != "manege"
        or parts[speculoos_index + 3] != "evidence"
        or path.suffix != ".json" or not re.fullmatch(r"invoke-[A-Za-z0-9][A-Za-z0-9_.-]*\.json", path.name)
    ):
        blockers.append("--runtime-invocation-evidence must point to a repo-safe Manège invoke-<id>.json file")
        return None
    return path


def _lane_worker_output_evidence_path(repo_root: Path, raw: str, blockers: list[str]) -> Path | None:
    blocker_count = len(blockers)
    _validate_relative_path(raw, "--worker-output-evidence", blockers, allow_repo_parent=True)
    if len(blockers) != blocker_count:
        return None
    path = repo_root / raw
    parts = path.parts
    speculoos_index = parts.index(".speculoos") if ".speculoos" in parts else -1
    if (
        speculoos_index < 0
        or len(parts) <= speculoos_index + 4
        or parts[speculoos_index + 1] != "manege"
        or parts[speculoos_index + 3] != "evidence"
        or path.suffix != ".json"
        or not path.name.startswith("worker-")
    ):
        blockers.append("--worker-output-evidence must point to a Manège worker-<id>.json file")
        return None
    return path


def _lane_session_ref_evidence_path(repo_root: Path, raw: str, blockers: list[str], *, label: str = "--session-ref-evidence") -> Path | None:
    blocker_count = len(blockers)
    _validate_relative_path(raw, label, blockers, allow_repo_parent=True)
    if len(blockers) != blocker_count:
        return None
    path = repo_root / raw
    parts = path.parts
    speculoos_index = parts.index(".speculoos") if ".speculoos" in parts else -1
    if (
        speculoos_index < 0
        or len(parts) <= speculoos_index + 4
        or parts[speculoos_index + 1] != "manege"
        or parts[speculoos_index + 3] != "evidence"
        or path.suffix != ".json"
        or not path.name.startswith("session-")
    ):
        blockers.append(f"{label} must point to a Manège session-<id>.json file")
        return None
    return path


def _lane_worker_registry_evidence_path(
    repo_root: Path,
    raw: str,
    blockers: list[str],
    *,
    label: str = "--worker-registry-evidence",
) -> Path | None:
    blocker_count = len(blockers)
    _validate_relative_path(raw, label, blockers, allow_repo_parent=True)
    if len(blockers) != blocker_count:
        return None
    path = repo_root / raw
    parts = path.parts
    speculoos_index = parts.index(".speculoos") if ".speculoos" in parts else -1
    if (
        speculoos_index < 0
        or len(parts) <= speculoos_index + 4
        or parts[speculoos_index + 1] != "manege"
        or parts[speculoos_index + 3] != "evidence"
        or path.suffix != ".json"
        or not path.name.startswith("worker-registry-")
    ):
        blockers.append(f"{label} must point to a Manège worker-registry-<id>.json file")
        return None
    return path


def _private_ref(value: object, label: str, blockers: list[str], *, required: bool = False) -> str:
    ref = _bounded_text(value, label, blockers, required=required, max_length=500)
    if not ref:
        return ""
    if not ref.startswith("openclaw-private://") or "\\" in ref or " " in ref or ".." in ref:
        blockers.append(f"{label} must use an openclaw-private:// private reference")
    return ref


def _optional_sha256(value: object, label: str, blockers: list[str]) -> str:
    digest = _text(value).lower()
    if digest and not HEX64_RE.fullmatch(digest):
        blockers.append(f"{label} must be a lowercase 64-character SHA-256 hex digest")
    return digest


def _normalized_relative_path(value: str) -> str:
    if not value:
        return ""
    parts = [part for part in PurePosixPath(value).parts if part and part != "."]
    return "/".join(parts) if parts else "."


def _path_matches_allowed(path: str, allowed_path: str) -> bool:
    allowed = _normalized_relative_path(allowed_path)
    changed_path = _normalized_relative_path(path)
    if allowed == ".":
        return bool(changed_path) and changed_path != "."
    return bool(allowed) and (changed_path == allowed or changed_path.startswith(f"{allowed}/"))


def _out_of_scope_files(changed_files: list[str], allowed_paths: list[str]) -> list[str]:
    if not allowed_paths:
        return []
    return [
        changed_file
        for changed_file in changed_files
        if not any(_path_matches_allowed(changed_file, allowed_path) for allowed_path in allowed_paths)
    ]


def _runtime_gate_summary(report: dict[str, Any] | None) -> dict[str, Any] | None:
    if not report:
        return None
    facts = report.get("facts") if isinstance(report.get("facts"), dict) else {}
    checks = report.get("checks") if isinstance(report.get("checks"), list) else []
    boussole = report.get("boussole") if isinstance(report.get("boussole"), dict) else {}
    compagnonnage = report.get("compagnonnage") if isinstance(report.get("compagnonnage"), dict) else {}
    availability = report.get("availability") if isinstance(report.get("availability"), dict) else {}
    detection = availability.get("detection") if isinstance(availability.get("detection"), dict) else {}
    return {
        "status": _text(report.get("status")) or "unknown",
        "task": _text(report.get("task")) or None,
        "facts": {key: _text(value) for key, value in facts.items() if str(key).startswith("runtime_gate_")},
        "boussole_status": _text(boussole.get("status")) or None,
        "compagnonnage_status": _text(compagnonnage.get("status")) or None,
        "availability_status": _text(detection.get("status")) or None,
        "checks": [
            {
                "name": _text(check.get("name")),
                "status": _text(check.get("status")),
                "detail": _text(check.get("detail")),
            }
            for check in checks
            if isinstance(check, dict)
        ],
    }


def _changed_files_from_evidence(value: object, label: str, blockers: list[str]) -> list[str]:
    if not isinstance(value, list):
        blockers.append(f"{label} changed_files must be a list")
        return []
    files: list[str] = []
    seen: set[str] = set()
    for index, item in enumerate(value, start=1):
        raw = str(item).strip()
        blocker_count = len(blockers)
        _validate_relative_path(raw, f"{label} changed_files[{index}]", blockers)
        if len(blockers) == blocker_count and raw not in seen:
            files.append(raw)
            seen.add(raw)
    return files


def _lane_from_run_evidence(evidence: dict[str, Any], label: str, blockers: list[str]) -> dict[str, str]:
    lane_value = evidence.get("lane")
    if not isinstance(lane_value, dict):
        blockers.append(f"{label} needs lane mapping")
        return {"id": "unknown", "task": "", "branch": ""}
    lane_id = _text(lane_value.get("id"))
    task = _text(lane_value.get("task"))
    branch = _text(lane_value.get("branch"))
    if not _safe_id(lane_id):
        blockers.append(f"{label} lane id must be a safe identifier")
    if branch and not _safe_branch(branch):
        blockers.append(f"{label} lane branch must be a safe branch-like value")
    return {"id": lane_id or "unknown", "task": task, "branch": branch}


def _lane_manifest_from_run_evidence(
    repo_root: Path,
    evidence: dict[str, Any],
    label: str,
    blockers: list[str],
) -> tuple[str, dict[str, Any] | None]:
    raw_manifest = _text(evidence.get("manifest"))
    if not raw_manifest:
        blockers.append(f"{label} needs manifest path before sequencing")
        return "", None
    manifest_path = _lane_manifest_path(repo_root, raw_manifest, blockers)
    if manifest_path is None:
        return raw_manifest, None
    manifest = _load_json_mapping(manifest_path, f"{label} lane manifest", blockers)
    if manifest is None:
        return raw_manifest, None
    if manifest.get("kind") != "manege_lane_manifest":
        blockers.append(f"{label} lane manifest kind must be manege_lane_manifest")
    return raw_manifest, manifest


def _lane_overlap_report(lanes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    owners: dict[str, list[str]] = {}
    for lane in lanes:
        lane_id = lane["lane"]["id"]
        for changed_file in lane["changed_files"]:
            owners.setdefault(changed_file, []).append(lane_id)
    overlaps: list[dict[str, Any]] = []
    for changed_file, lane_ids in sorted(owners.items()):
        unique_lane_ids = sorted(dict.fromkeys(lane_ids))
        if len(unique_lane_ids) > 1:
            overlaps.append({"path": changed_file, "lanes": unique_lane_ids})
    return overlaps


def _lane_sequence_actions(rebase_required: bool) -> list[str]:
    actions = []
    if rebase_required:
        actions.extend(
            [
                "sync base branch to current head",
                "rebase lane branch onto current base in its lane worktree",
                "rerun lane validation and refresh run evidence",
            ]
        )
    else:
        actions.append("verify lane branch still matches recorded head")
    actions.extend(
        [
            "request exact-head review for the lane head",
            "merge exactly one accepted lane through the policy-gated merge path",
            "refresh base head before evaluating the next lane",
        ]
    )
    return actions


def _changed_files(worktree_root: Path) -> list[str]:
    status = _git_output(worktree_root, "status", "--short", "--untracked-files=all")
    files: list[str] = []
    for line in status.splitlines():
        raw = line[3:].strip() if len(line) > 3 else ""
        if " -> " in raw:
            raw = raw.split(" -> ", 1)[1].strip()
        if raw:
            files.append(raw)
    return sorted(dict.fromkeys(files))


def _changed_files_since_head(worktree_root: Path, head_sha: str, blockers: list[str]) -> list[str]:
    files = _changed_files(worktree_root)
    if head_sha:
        try:
            committed = _git_output(worktree_root, "diff", "--name-only", head_sha, "HEAD")
        except subprocess.CalledProcessError:
            blockers.append("lane worktree cannot diff current HEAD against launch head")
            committed = ""
        files.extend(path.strip() for path in committed.splitlines() if path.strip())
    safe_files: list[str] = []
    seen: set[str] = set()
    for index, raw in enumerate(files, start=1):
        blocker_count = len(blockers)
        _validate_relative_path(raw, f"worker changed_files[{index}]", blockers)
        if len(blockers) == blocker_count and raw not in seen:
            safe_files.append(raw)
            seen.add(raw)
    return sorted(safe_files)


def _split_evidence_changed_files(changed_files: list[str], evidence_dir: str) -> tuple[list[str], list[str]]:
    evidence_prefix = f"{evidence_dir.rstrip('/')}/" if evidence_dir else ""
    if not evidence_prefix:
        return [], changed_files
    evidence_files = [path for path in changed_files if path == evidence_dir.rstrip("/") or path.startswith(evidence_prefix)]
    payload_files = [path for path in changed_files if path not in evidence_files]
    return evidence_files, payload_files


def _git_worktree_paths(repo_root: Path) -> set[str]:
    try:
        output = _git_output(repo_root, "worktree", "list", "--porcelain")
    except subprocess.CalledProcessError:
        return set()
    paths: set[str] = set()
    for line in output.splitlines():
        if line.startswith("worktree "):
            paths.add(str(Path(line.split(" ", 1)[1]).resolve()))
    return paths


def _lane_status_from_manifest(repo_root: Path, raw_manifest: str, label: str, blockers: list[str]) -> dict[str, Any] | None:
    manifest_path = _lane_manifest_path(repo_root, raw_manifest, blockers)
    if manifest_path is None:
        return None
    manifest = _load_json_mapping(manifest_path, label, blockers)
    if manifest is None:
        return None
    worktree_root = _worktree_root_from_manifest_path(manifest_path, blockers)
    if worktree_root is None:
        return None
    if manifest.get("kind") != "manege_lane_manifest":
        blockers.append(f"{label} kind must be manege_lane_manifest")
    lane_value = manifest.get("lane")
    if not isinstance(lane_value, dict):
        blockers.append(f"{label} needs lane mapping")
        lane = {"id": "unknown", "task": "", "branch": ""}
    else:
        lane = {
            "id": _text(lane_value.get("id")) or "unknown",
            "task": _text(lane_value.get("task")),
            "branch": _text(lane_value.get("branch")),
        }
        if not _safe_id(lane["id"]):
            blockers.append(f"{label} lane id must be a safe identifier")
        if lane["branch"] and not _safe_branch(lane["branch"]):
            blockers.append(f"{label} lane branch must be a safe branch-like value")
    evidence_dir = _text(manifest.get("evidence_dir"))
    if not evidence_dir:
        blockers.append(f"{label} needs evidence_dir")
    else:
        _validate_relative_path(evidence_dir, f"{label} evidence_dir", blockers)

    registered_paths = _git_worktree_paths(repo_root)
    worktree_exists = worktree_root.exists()
    is_git_worktree = False
    current_branch = ""
    head_sha = ""
    changed_files: list[str] = []
    evidence_files: list[str] = []
    payload_changed_files: list[str] = []
    if worktree_exists:
        try:
            _git_output(worktree_root, "rev-parse", "--is-inside-work-tree")
            is_git_worktree = True
            current_branch = _git_output(worktree_root, "branch", "--show-current")
            head_sha = _git_output(worktree_root, "rev-parse", "HEAD")
            changed_files = _changed_files(worktree_root)
        except subprocess.CalledProcessError:
            is_git_worktree = False
    evidence_files, payload_changed_files = _split_evidence_changed_files(changed_files, evidence_dir)

    if not worktree_exists:
        lane_status = "missing"
    elif not is_git_worktree:
        lane_status = "not_git_worktree"
    elif payload_changed_files:
        lane_status = "dirty"
    elif evidence_files:
        lane_status = "evidence_only"
    else:
        lane_status = "clean"

    return {
        "lane": lane,
        "manifest": raw_manifest,
        "worktree_path": str(worktree_root),
        "worktree_registered": str(worktree_root.resolve()) in registered_paths,
        "worktree_exists": worktree_exists,
        "is_git_worktree": is_git_worktree,
        "current_branch": current_branch or None,
        "head_sha": head_sha or None,
        "evidence_dir": evidence_dir or None,
        "status": lane_status,
        "changed_files": changed_files,
        "evidence_files": evidence_files,
        "payload_changed_files": payload_changed_files,
    }


def _run_lane_command(worktree_root: Path, command: str, timeout_seconds: int, max_output_bytes: int) -> dict[str, Any]:
    result: dict[str, Any] = {
        "command": command,
        "argv": [],
        "status": "failed",
        "returncode": None,
        "stdout": "",
        "stderr": "",
    }
    try:
        argv = shlex.split(command)
    except ValueError as exc:
        result["stderr"] = f"invalid argv: {exc}"
        return result
    result["argv"] = argv
    if not argv:
        result["stderr"] = "empty command"
        return result
    try:
        completed = subprocess.run(
            argv,
            cwd=worktree_root,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout_seconds,
        )
    except FileNotFoundError as exc:
        result["stderr"] = str(exc)
        return result
    except subprocess.TimeoutExpired as exc:
        result.update(
            {
                "status": "timeout",
                "stdout": _truncate(exc.stdout or "", max_output_bytes),
                "stderr": _truncate(exc.stderr or "", max_output_bytes),
            }
        )
        return result
    result.update(
        {
            "returncode": completed.returncode,
            "stdout": _truncate(completed.stdout, max_output_bytes),
            "stderr": _truncate(completed.stderr, max_output_bytes),
            "status": "passed" if completed.returncode == 0 else "failed",
        }
    )
    return result


def _run_private_runtime_command(
    worktree_root: Path,
    command: str,
    timeout_seconds: int,
    max_output_bytes: int,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "argv_count": 0,
        "status": "failed",
        "returncode": None,
        "stdout_bytes": 0,
        "stderr_bytes": 0,
        "stdout_sha256": None,
        "stderr_sha256": None,
        "stdout_truncated": False,
        "stderr_truncated": False,
    }
    try:
        argv = shlex.split(command)
    except ValueError as exc:
        result["error"] = f"invalid argv: {exc}"
        return result
    result["argv_count"] = len(argv)
    if not argv:
        result["error"] = "empty command"
        return result
    try:
        completed = subprocess.run(
            argv,
            cwd=worktree_root,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout_seconds,
        )
    except FileNotFoundError as exc:
        result["error"] = str(exc)
        return result
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout or b""
        stderr = exc.stderr or b""
        result.update(
            {
                "status": "timeout",
                "stdout_bytes": len(stdout),
                "stderr_bytes": len(stderr),
                "stdout_sha256": hashlib.sha256(stdout[:max_output_bytes]).hexdigest() if stdout else None,
                "stderr_sha256": hashlib.sha256(stderr[:max_output_bytes]).hexdigest() if stderr else None,
                "stdout_truncated": len(stdout) > max_output_bytes,
                "stderr_truncated": len(stderr) > max_output_bytes,
            }
        )
        return result
    stdout = completed.stdout or b""
    stderr = completed.stderr or b""
    result.update(
        {
            "returncode": completed.returncode,
            "stdout_bytes": len(stdout),
            "stderr_bytes": len(stderr),
            "stdout_sha256": hashlib.sha256(stdout[:max_output_bytes]).hexdigest() if stdout else None,
            "stderr_sha256": hashlib.sha256(stderr[:max_output_bytes]).hexdigest() if stderr else None,
            "stdout_truncated": len(stdout) > max_output_bytes,
            "stderr_truncated": len(stderr) > max_output_bytes,
            "status": "passed" if completed.returncode == 0 else "failed",
        }
    )
    return result


def _manege_compagnon_gate(
    args: Namespace,
    task: str | None,
    *,
    dry_run: bool,
    command_count: int,
    blockers: list[str],
    warnings: list[str],
    checks: list[dict[str, str]],
    facts: dict[str, str],
) -> dict[str, Any] | None:
    compagnon = _text(getattr(args, "compagnon", None))
    if not compagnon:
        return None

    mode = _text(getattr(args, "compagnon_mode", None)) or "validation"
    boussole_profile = _text(getattr(args, "boussole_profile", None))
    config_file = _text(getattr(args, "config_file", None)) or None
    require_available = bool(getattr(args, "require_compagnon_available", False))

    resolve_args = Namespace(
        repo=getattr(args, "repo", "."),
        base=getattr(args, "base", "dev"),
        repo_slug=getattr(args, "repo_slug", None),
        config_file=config_file,
        compagnon=compagnon,
        mode=mode,
        task=task,
        boussole_profile=boussole_profile or None,
        context=["manege lane run"],
        json=True,
    )
    resolution_report = collect_compagnonnage_resolve(resolve_args)
    resolution = resolution_report.get("resolution") if isinstance(resolution_report.get("resolution"), dict) else None
    if resolution_report.get("warnings"):
        warnings.extend(str(item) for item in resolution_report["warnings"])
    if resolution_report.get("blockers"):
        blockers.extend(f"compagnon resolve: {item}" for item in resolution_report["blockers"])
    checks.append(
        _check(
            "manege_compagnon_resolve",
            "blocked" if resolution_report.get("blockers") else "passed",
            compagnon,
        )
    )

    detection_report: dict[str, Any] | None = None
    detection: dict[str, Any] | None = None
    if require_available:
        detect_args = Namespace(
            repo=getattr(args, "repo", "."),
            base=getattr(args, "base", "dev"),
            repo_slug=getattr(args, "repo_slug", None),
            config_file=config_file,
            compagnon=compagnon,
            mode=mode,
            dry_run=False,
            json=True,
        )
        detection_report = collect_compagnonnage_detect(detect_args)
        detection = detection_report.get("detection") if isinstance(detection_report.get("detection"), dict) else None
        if detection_report.get("warnings"):
            warnings.extend(str(item) for item in detection_report["warnings"])
        if detection_report.get("blockers"):
            blockers.extend(f"compagnon detect: {item}" for item in detection_report["blockers"])
        status = _text(detection.get("status") if detection else None)
        if status == "unavailable":
            blockers.append(f"Compagnon {compagnon} availability is unavailable")
        checks.append(
            _check(
                "manege_compagnon_availability",
                "blocked" if detection_report.get("blockers") or status == "unavailable" else "passed",
                status or "missing",
            )
        )

    adapter_key = _text(resolution.get("adapter_key") if resolution else None)
    permission_tier = _text(resolution.get("permission_tier") if resolution else None)
    if command_count and not dry_run and adapter_key and adapter_key != "local-command":
        blockers.append("manege run can execute --command only with the local-command Compagnon adapter")
        checks.append(_check("manege_compagnon_live_adapter", "blocked", adapter_key))
    elif adapter_key:
        checks.append(_check("manege_compagnon_live_adapter", "passed", adapter_key))

    facts["manege_compagnon"] = compagnon
    facts["manege_compagnon_mode"] = mode
    facts["manege_compagnon_adapter"] = adapter_key or "missing"
    if boussole_profile:
        facts["manege_compagnon_boussole_profile"] = boussole_profile

    unavailable = bool(detection and _text(detection.get("status")) == "unavailable")
    return {
        "required": True,
        "compagnon": compagnon,
        "mode": mode,
        "boussole_profile": boussole_profile or None,
        "adapter_key": adapter_key or None,
        "permission_tier": permission_tier or None,
        "shell_policy": resolution.get("shell_policy") if resolution else None,
        "timeout_policy": resolution.get("timeout_policy") if resolution else None,
        "evidence": resolution.get("evidence") if resolution else None,
        "availability": detection,
        "require_available": require_available,
        "status": "blocked" if resolution_report.get("blockers") or (detection_report and detection_report.get("blockers")) or unavailable else "passed",
        "private_boundary": "no private command material emitted by Compagnonnage",
    }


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


def _manege_run(args: Namespace) -> int:
    report, facts, warnings, blockers, checks = _base_report(args, "manege run")
    repo_root = Path(report["repo"])
    raw_manifest = _text(getattr(args, "lane_manifest", None))
    if not raw_manifest:
        blockers.append("manege run needs --lane-manifest")
    manifest_path = _lane_manifest_path(repo_root, raw_manifest, blockers) if raw_manifest else None
    manifest = _load_json_mapping(manifest_path, "lane manifest", blockers) if manifest_path and not blockers else None
    worktree_root = _worktree_root_from_manifest_path(manifest_path, blockers) if manifest_path and not blockers else None

    commands = _list(getattr(args, "run_command", []))
    if not commands:
        blockers.append("manege run needs at least one --command")
    run_id = _text(getattr(args, "run_id", None)) or "lane-run"
    if not _safe_id(run_id):
        blockers.append("manege run needs safe --run-id")
    timeout_seconds = _positive_int(getattr(args, "timeout_seconds", None)) or 120
    max_output_bytes = _positive_int(getattr(args, "max_output_bytes", None)) or 12000
    max_changed_files = _positive_int(getattr(args, "max_changed_files", None)) or 100
    confirm_run = bool(getattr(args, "confirm_run", False))
    dry_run = bool(getattr(args, "dry_run", False)) or not confirm_run
    if confirm_run and getattr(args, "dry_run", False):
        warnings.append("--dry-run was supplied with --confirm-run; no commands will be executed")

    lane: dict[str, Any] = {}
    evidence_dir = ""
    rebase_evidence: dict[str, Any] | None = None
    if manifest:
        if manifest.get("kind") != "manege_lane_manifest":
            blockers.append("lane manifest kind must be manege_lane_manifest")
        lane_value = manifest.get("lane")
        if not isinstance(lane_value, dict):
            blockers.append("lane manifest needs lane mapping")
        else:
            lane = lane_value
        evidence_dir = _text(manifest.get("evidence_dir"))
        if not evidence_dir:
            blockers.append("lane manifest needs evidence_dir")
        else:
            _validate_relative_path(evidence_dir, "lane manifest evidence_dir", blockers)
        rebase_value = manifest.get("rebase")
        if isinstance(rebase_value, dict) and rebase_value.get("fresh_run_required") is True:
            rebase_evidence = {
                "evidence_file": _text(rebase_value.get("latest_evidence")) or None,
                "old_head_sha": _text(rebase_value.get("old_head_sha")) or None,
                "new_head_sha": _text(rebase_value.get("new_head_sha")) or None,
                "fresh_run_required": True,
                "fresh_exact_head_review_required": bool(rebase_value.get("fresh_exact_head_review_required")),
            }
    if worktree_root and not (worktree_root / ".git").exists():
        try:
            _git_output(worktree_root, "rev-parse", "--is-inside-work-tree")
        except subprocess.CalledProcessError:
            blockers.append("lane worktree is not a git worktree")

    executor_profile = _manege_compagnon_gate(
        args,
        report["task"],
        dry_run=dry_run,
        command_count=len(commands),
        blockers=blockers,
        warnings=warnings,
        checks=checks,
        facts=facts,
    )
    checks.append(_check("manege_run_write_gate", "passed" if confirm_run else "info", "--confirm-run" if confirm_run else "dry-run by default"))
    checks.append(_check("manege_run_command_count", "passed" if commands else "blocked", str(len(commands))))

    command_results: list[dict[str, Any]] = []
    changed_files: list[str] = []
    lane_head_sha = ""
    evidence_path = worktree_root / evidence_dir / f"run-{run_id}.json" if worktree_root and evidence_dir else None
    evidence_display = _lane_run_evidence_display(raw_manifest, run_id, _text(lane.get("id"))) if raw_manifest else None
    if not blockers and not dry_run and worktree_root:
        for command in commands:
            result = _run_lane_command(worktree_root, command, timeout_seconds, max_output_bytes)
            command_results.append(result)
            if result["status"] != "passed":
                blockers.append(f"lane command {result['status']}: {command}")
                break
        changed_files = _changed_files(worktree_root)
        try:
            lane_head_sha = _git_output(worktree_root, "rev-parse", "HEAD")
        except subprocess.CalledProcessError:
            blockers.append("lane worktree HEAD is not resolvable after run")
        if len(changed_files) > max_changed_files:
            blockers.append(f"changed files exceed --max-changed-files: {len(changed_files)}")
        evidence = {
            "schema_version": "0.1",
            "kind": "manege_lane_run_evidence",
            "run_id": run_id,
            "lane": lane,
            "manifest": raw_manifest,
            "status": "blocked" if blockers else "completed",
            "head_sha": lane_head_sha or None,
            "rebase_evidence": rebase_evidence,
            "commands": command_results,
            "executor_profile": executor_profile,
            "changed_files": changed_files,
            "limits": {
                "timeout_seconds": timeout_seconds,
                "max_output_bytes": max_output_bytes,
                "max_changed_files": max_changed_files,
            },
            "safety_boundary": {
                "executor_spawned": False,
                "branch_pushed": False,
                "pull_request_opened": False,
                "merge_performed": False,
                "release_performed": False,
                "provider_call_performed": False,
            },
        }
        assert evidence_path is not None
        evidence_path.parent.mkdir(parents=True, exist_ok=True)
        evidence_path.write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    facts["manege_run_dry_run"] = "true" if dry_run else "false"
    facts["manege_run_commands"] = str(len(commands))
    report.update(
        {
            "status": "blocked" if blockers else "planned" if dry_run else "completed",
            "dry_run": dry_run,
            "lane_manifest": raw_manifest or None,
            "worktree_path": str(worktree_root) if worktree_root else None,
            "run_id": run_id,
            "head_sha": lane_head_sha or None,
            "rebase_evidence": rebase_evidence,
            "commands": commands,
            "executor_profile": executor_profile,
            "command_results": command_results,
            "changed_files": changed_files,
            "evidence_file": evidence_display,
            "write_boundary": {
                "evidence_written": bool(command_results) and not dry_run,
                "executor_spawned": False,
                "branch_pushed": False,
                "pull_request_opened": False,
                "merge_performed": False,
                "release_performed": False,
                "external_calls": False,
            },
        }
    )
    emit_report(report, bool(getattr(args, "json", False)))
    return 1 if blockers else 0


def _bounded_text(value: object, label: str, blockers: list[str], *, required: bool = False, max_length: int = 240) -> str:
    text = _text(value)
    if required and not text:
        blockers.append(f"{label} is required")
        return ""
    if text and ("\n" in text or "\r" in text):
        blockers.append(f"{label} must be a single line")
    if len(text) > max_length:
        blockers.append(f"{label} must be at most {max_length} characters")
    return text


def _bounded_text_list(values: object, label: str, blockers: list[str], *, max_items: int = 20, max_length: int = 240) -> list[str]:
    items = _list(values)
    if len(items) > max_items:
        blockers.append(f"{label} may be supplied at most {max_items} times")
    for item in items:
        if "\n" in item or "\r" in item:
            blockers.append(f"{label} values must be single-line")
        if len(item) > max_length:
            blockers.append(f"{label} values must be at most {max_length} characters")
    return items


def _manege_worker_registry(args: Namespace) -> int:
    report, facts, warnings, blockers, checks = _base_report(args, "manege worker-registry")
    repo_root = Path(report["repo"])
    raw_launch_inputs = _list(getattr(args, "launch_evidence", []))
    raw_session_inputs = _list(getattr(args, "session_ref_evidence", []))
    raw_worker_inputs = _list(getattr(args, "worker_output_evidence", []))
    raw_run_inputs = _list(getattr(args, "run_evidence", []))
    if not any((raw_launch_inputs, raw_session_inputs, raw_worker_inputs, raw_run_inputs)):
        blockers.append(
            "manege worker-registry needs at least one --launch-evidence, --session-ref-evidence, --worker-output-evidence, or --run-evidence"
        )
    _block_duplicates(raw_launch_inputs, "launch evidence", blockers)
    _block_duplicates(raw_session_inputs, "session ref evidence", blockers)
    _block_duplicates(raw_worker_inputs, "worker output evidence", blockers)
    _block_duplicates(raw_run_inputs, "run evidence", blockers)

    registry_id = _text(getattr(args, "registry_id", None)) or "lane-workers"
    if not _safe_id(registry_id):
        blockers.append("manege worker-registry needs safe --registry-id")

    confirm_registry = bool(getattr(args, "confirm_registry", False))
    dry_run = bool(getattr(args, "dry_run", False)) or not confirm_registry
    if confirm_registry and getattr(args, "dry_run", False):
        warnings.append("--dry-run was supplied with --confirm-registry; no worker registry evidence will be written")

    context = {
        "task": _text(report["task"]),
        "lane_id": "",
        "lane_branch": "",
        "manifest": "",
        "head_sha": "",
    }
    launches: dict[str, dict[str, Any]] = {}
    workers: dict[str, dict[str, Any]] = {}
    attempts: dict[str, dict[str, Any]] = {}
    anchor_raw = ""

    def note_anchor(raw: str) -> None:
        nonlocal anchor_raw
        if raw and not anchor_raw:
            anchor_raw = raw

    def bind_context(*, task: str, lane: dict[str, Any], manifest: str, head_sha: str, label: str) -> None:
        task = _text(task)
        if task:
            if report["task"] and report["task"] != task:
                blockers.append(f"{label} task must match --task")
            elif not report["task"]:
                report["task"] = task
            if context["task"] and context["task"] != task:
                blockers.append(f"{label} task must match the worker registry task")
            else:
                context["task"] = task

        lane_id = _text(lane.get("id")) if isinstance(lane, dict) else ""
        lane_branch = _text(lane.get("branch")) if isinstance(lane, dict) else ""
        if lane_id:
            if context["lane_id"] and context["lane_id"] != lane_id:
                blockers.append(f"{label} lane id must match the worker registry lane")
            else:
                context["lane_id"] = lane_id
        if lane_branch:
            if context["lane_branch"] and context["lane_branch"] != lane_branch:
                blockers.append(f"{label} lane branch must match the worker registry lane")
            else:
                context["lane_branch"] = lane_branch

        manifest = _text(manifest)
        if manifest:
            if context["manifest"] and context["manifest"] != manifest:
                blockers.append(f"{label} manifest must match the worker registry manifest")
            else:
                context["manifest"] = manifest

        head_sha = _text(head_sha).lower()
        if head_sha:
            if context["head_sha"] and context["head_sha"] != head_sha:
                blockers.append(f"{label} head SHA must match the worker registry head")
            else:
                context["head_sha"] = head_sha

    def ensure_attempt(
        *,
        raw_launch: str,
        label_hint: str,
        private_ref: str = "",
        session_id: str = "",
        worker_id: str = "",
        launch_id: str = "",
        handoff_id: str = "",
    ) -> dict[str, Any]:
        key_suffix = private_ref or session_id or worker_id or launch_id or handoff_id or label_hint
        key = f"{raw_launch}::{key_suffix}"
        if key not in attempts:
            launch_summary = launches.get(raw_launch, {})
            attempts[key] = {
                "label": label_hint or Path(raw_launch).stem or "attempt",
                "launch_evidence": raw_launch or None,
                "launch_id": launch_id or _text(launch_summary.get("launch_id")) or None,
                "handoff_id": handoff_id or _text(launch_summary.get("handoff_id")) or None,
                "session_id": None,
                "worker_id": None,
                "run_id": None,
                "backend": launch_summary.get("backend") if isinstance(launch_summary.get("backend"), dict) else {},
                "command_profile": {},
                "private_ref": private_ref or None,
                "reason_code": None,
                "state": "launch_ready",
                "next_action": "start-session",
                "launch_head_sha": _text(launch_summary.get("head_sha")) or context["head_sha"] or None,
                "launch": launch_summary or None,
                "session_lifecycle": None,
                "worker_output": None,
                "admitted_run": None,
                "created_at": _text(launch_summary.get("created_at")) or None,
            }
        return attempts[key]

    def update_created_at(attempt: dict[str, Any], created_at: str) -> None:
        created_at = _text(created_at)
        if not created_at:
            return
        current = _text(attempt.get("created_at"))
        if not current or created_at > current:
            attempt["created_at"] = created_at

    def ensure_launch(raw_launch: str, label: str) -> dict[str, Any] | None:
        raw_launch = _text(raw_launch)
        if not raw_launch:
            return None
        note_anchor(raw_launch)
        if raw_launch in launches:
            return launches[raw_launch]
        launch_path = _lane_launch_evidence_path(repo_root, raw_launch, blockers)
        launch_evidence = _load_json_mapping(launch_path, label, blockers) if launch_path else None
        summary = (
            _launch_summary_from_evidence(launch_evidence, label, blockers, raw_launch=raw_launch)
            if launch_evidence
            else None
        )
        if summary:
            bind_context(
                task=_text(summary.get("task")),
                lane=summary.get("lane") if isinstance(summary.get("lane"), dict) else {},
                manifest=_text(summary.get("manifest")),
                head_sha=_text(summary.get("head_sha")),
                label=label,
            )
        launches[raw_launch] = summary or {}
        return summary

    def ensure_worker(raw_worker: str, label: str) -> dict[str, Any] | None:
        raw_worker = _text(raw_worker)
        if not raw_worker:
            return None
        note_anchor(raw_worker)
        if raw_worker in workers:
            return workers[raw_worker]
        worker_path = _lane_worker_output_evidence_path(repo_root, raw_worker, blockers)
        worker_evidence = _load_json_mapping(worker_path, label, blockers) if worker_path else None
        summary = (
            _worker_output_summary_from_evidence(worker_evidence, label, blockers, raw_worker=raw_worker)
            if worker_evidence
            else None
        )
        if summary:
            bind_context(
                task=_text(summary.get("task")),
                lane=summary.get("lane") if isinstance(summary.get("lane"), dict) else {},
                manifest=_text(summary.get("manifest")),
                head_sha=_text(summary.get("launch_head_sha")),
                label=label,
            )
            raw_launch = _text(summary.get("launch_evidence"))
            launch_summary = ensure_launch(raw_launch, f"{label} launch evidence") if raw_launch else None
            if launch_summary:
                if _text(launch_summary.get("launch_id")) and _text(summary.get("launch_id")) and _text(launch_summary.get("launch_id")) != _text(summary.get("launch_id")):
                    blockers.append(f"{label} launch_id must match launch evidence")
                if _text(launch_summary.get("handoff_id")) and _text(summary.get("handoff_id")) and _text(launch_summary.get("handoff_id")) != _text(summary.get("handoff_id")):
                    blockers.append(f"{label} handoff_id must match launch evidence")
        workers[raw_worker] = summary or {}
        return summary

    for index, raw_launch in enumerate(raw_launch_inputs, start=1):
        ensure_launch(raw_launch, f"launch evidence[{index}]")

    for index, raw_session in enumerate(raw_session_inputs, start=1):
        note_anchor(raw_session)
        session_path = _lane_session_ref_evidence_path(repo_root, raw_session, blockers)
        session_evidence = _load_json_mapping(session_path, f"session ref evidence[{index}]", blockers) if session_path else None
        summary = (
            _session_lifecycle_from_evidence(
                session_evidence,
                f"session ref evidence[{index}]",
                blockers,
                raw_evidence=raw_session,
            )
            if session_evidence
            else None
        )
        if not summary:
            continue
        launch_summary = ensure_launch(_text(summary.get("launch_evidence")), f"session ref evidence[{index}] launch evidence")
        bind_context(
            task=_text((summary.get("lane") or {}).get("task")),
            lane=summary.get("lane") if isinstance(summary.get("lane"), dict) else {},
            manifest=_text(launch_summary.get("manifest")) if launch_summary else "",
            head_sha=_text(summary.get("launch_head_sha")),
            label=f"session ref evidence[{index}]",
        )
        attempt = ensure_attempt(
            raw_launch=_text(summary.get("launch_evidence")),
            label_hint=_text(summary.get("session_id")) or _text(summary.get("launch_id")) or "session",
            private_ref=_text(summary.get("ref")),
            session_id=_text(summary.get("session_id")),
            launch_id=_text(summary.get("launch_id")) or (_text(launch_summary.get("launch_id")) if launch_summary else ""),
            handoff_id=_text(launch_summary.get("handoff_id")) if launch_summary else "",
        )
        if attempt.get("session_lifecycle"):
            blockers.append(f"duplicate worker-registry attempt for session ref evidence[{index}]")
            continue
        attempt["session_id"] = _text(summary.get("session_id")) or attempt.get("session_id")
        attempt["private_ref"] = _text(summary.get("ref")) or attempt.get("private_ref")
        attempt["reason_code"] = _text(summary.get("reason_code")) or None
        attempt["backend"] = summary.get("backend") if isinstance(summary.get("backend"), dict) else attempt.get("backend")
        attempt["command_profile"] = (
            summary.get("command_profile") if isinstance(summary.get("command_profile"), dict) else attempt.get("command_profile")
        )
        attempt["session_lifecycle"] = summary
        update_created_at(attempt, _text(summary.get("created_at")))

    for index, raw_worker in enumerate(raw_worker_inputs, start=1):
        summary = ensure_worker(raw_worker, f"worker output evidence[{index}]")
        if not summary:
            continue
        attempt = ensure_attempt(
            raw_launch=_text(summary.get("launch_evidence")),
            label_hint=_text(summary.get("worker_id")) or _text(summary.get("launch_id")) or "worker",
            private_ref=_text((summary.get("private_output") or {}).get("ref")),
            worker_id=_text(summary.get("worker_id")),
            launch_id=_text(summary.get("launch_id")),
            handoff_id=_text(summary.get("handoff_id")),
        )
        if attempt.get("worker_output"):
            blockers.append(f"duplicate worker-registry attempt for worker output evidence[{index}]")
            continue
        attempt["worker_id"] = _text(summary.get("worker_id")) or attempt.get("worker_id")
        attempt["private_ref"] = _text((summary.get("private_output") or {}).get("ref")) or attempt.get("private_ref")
        attempt["backend"] = summary.get("backend") if isinstance(summary.get("backend"), dict) else attempt.get("backend")
        attempt["worker_output"] = summary
        update_created_at(attempt, _text(summary.get("created_at")))

    for index, raw_run in enumerate(raw_run_inputs, start=1):
        note_anchor(raw_run)
        run_path = _lane_run_evidence_path(repo_root, raw_run, blockers)
        run_evidence = _load_json_mapping(run_path, f"run evidence[{index}]", blockers) if run_path else None
        summary = (
            _admitted_worker_run_summary_from_evidence(run_evidence, f"run evidence[{index}]", blockers, raw_run=raw_run)
            if run_evidence
            else None
        )
        if not summary:
            continue
        bind_context(
            task=_text(summary.get("task")),
            lane=summary.get("lane") if isinstance(summary.get("lane"), dict) else {},
            manifest=_text(summary.get("manifest")),
            head_sha=_text(summary.get("head_sha")),
            label=f"run evidence[{index}]",
        )
        worker_admission = summary.get("worker_admission") if isinstance(summary.get("worker_admission"), dict) else {}
        source_worker = _text(worker_admission.get("source_worker_output_evidence"))
        worker_summary = ensure_worker(source_worker, f"run evidence[{index}] source worker output") if source_worker else None
        source_launch = _text(worker_admission.get("source_launch_evidence")) or (
            _text(worker_summary.get("launch_evidence")) if worker_summary else ""
        )
        if source_launch:
            ensure_launch(source_launch, f"run evidence[{index}] source launch evidence")
        private_output = worker_admission.get("private_output") if isinstance(worker_admission.get("private_output"), dict) else {}
        session_lifecycle = (
            worker_admission.get("session_lifecycle") if isinstance(worker_admission.get("session_lifecycle"), dict) else {}
        )
        attempt = ensure_attempt(
            raw_launch=source_launch,
            label_hint=_text(worker_admission.get("worker_id")) or _text(summary.get("run_id")) or "admitted-run",
            private_ref=_text(private_output.get("ref")) or _text(session_lifecycle.get("ref")),
            session_id=_text(session_lifecycle.get("session_id")),
            worker_id=_text(worker_admission.get("worker_id")),
            launch_id=_text(worker_summary.get("launch_id") if worker_summary else ""),
            handoff_id=_text(worker_summary.get("handoff_id") if worker_summary else ""),
        )
        if attempt.get("admitted_run"):
            blockers.append(f"duplicate worker-registry attempt for run evidence[{index}]")
            continue
        attempt["run_id"] = _text(summary.get("run_id")) or attempt.get("run_id")
        attempt["private_ref"] = _text(private_output.get("ref")) or attempt.get("private_ref")
        attempt["admitted_run"] = summary
        update_created_at(attempt, _text(summary.get("created_at")))

    attempt_items = list(attempts.values())
    if not attempt_items and not blockers:
        blockers.append("manege worker-registry did not resolve any usable attempt evidence")

    def classify_attempt(attempt: dict[str, Any]) -> tuple[str, str]:
        if attempt.get("admitted_run"):
            return "completed", "none"
        session = attempt.get("session_lifecycle") if isinstance(attempt.get("session_lifecycle"), dict) else {}
        worker = attempt.get("worker_output") if isinstance(attempt.get("worker_output"), dict) else {}
        session_state = _text(session.get("state"))
        worker_status = _text(worker.get("status"))
        worker_result = _text(worker.get("result"))
        if worker and worker_status == "worker_output_ready" and worker_result == "completed":
            if session_state and session_state != "completed":
                return "blocked", "resolve-session-lifecycle"
            return "admission_ready", "admit-worker"
        if session_state in ("created", "attached", "running"):
            return "active_session", "wait"
        if session_state in ("failed", "cancelled", "timeout"):
            return "handoff_required", "handoff-gate"
        if session_state == "completed":
            return "blocked", "record-worker-output"
        if worker:
            return "blocked", "review-worker-output"
        if attempt.get("launch_evidence"):
            return "launch_ready", "start-session"
        return "blocked", "review-evidence"

    for attempt in attempt_items:
        attempt_state, next_action = classify_attempt(attempt)
        attempt["state"] = attempt_state
        attempt["next_action"] = next_action

    attempt_items.sort(key=lambda item: (_text(item.get("created_at")), _text(item.get("label"))))
    latest_attempt = attempt_items[-1] if attempt_items else None
    completed_attempts = [item for item in attempt_items if _text(item.get("state")) == "completed"]
    active_attempts = [item for item in attempt_items if _text(item.get("state")) == "active_session"]
    admission_ready_attempts = [item for item in attempt_items if _text(item.get("state")) == "admission_ready"]
    terminal_attempts = [item for item in attempt_items if _text(item.get("state")) == "handoff_required"]
    latest_terminal = terminal_attempts[-1] if terminal_attempts else None

    if completed_attempts:
        flow_state = "completed"
        flow_next_action = "none"
    elif active_attempts:
        flow_state = "active_session"
        flow_next_action = "wait"
    elif admission_ready_attempts:
        flow_state = "admission_ready"
        flow_next_action = "admit-worker"
    elif latest_attempt and _text(latest_attempt.get("state")) == "handoff_required":
        flow_state = "handoff_required"
        flow_next_action = "handoff-gate"
    else:
        flow_state = "blocked"
        flow_next_action = "review-evidence"

    registry_anchor = anchor_raw or (raw_launch_inputs + raw_session_inputs + raw_worker_inputs + raw_run_inputs)[0]
    registry_path = (repo_root / registry_anchor).with_name(f"worker-registry-{registry_id}.json") if registry_anchor else None
    registry_display = _lane_worker_registry_evidence_display(registry_anchor, registry_id) if registry_anchor else None

    registry_record = {
        "schema_version": "0.1",
        "kind": "manege_worker_registry_evidence",
        "registry_id": registry_id,
        "status": "planned" if dry_run else "registry_ready",
        "task": report["task"],
        "lane": {
            "id": context["lane_id"] or "unknown",
            "task": report["task"],
            "branch": context["lane_branch"] or "",
        },
        "manifest": context["manifest"] or None,
        "head_sha": context["head_sha"] or None,
        "attempts": attempt_items,
        "flow": {
            "state": flow_state,
            "next_action": flow_next_action,
            "attempt_count": len(attempt_items),
            "active_attempt_labels": [_text(item.get("label")) for item in active_attempts],
            "terminal_attempt_labels": [_text(item.get("label")) for item in terminal_attempts],
            "admission_ready_attempt_labels": [_text(item.get("label")) for item in admission_ready_attempts],
            "completed_run_labels": [_text(item.get("label")) for item in completed_attempts],
            "latest_attempt_label": _text(latest_attempt.get("label")) if latest_attempt else None,
            "latest_terminal_attempt_label": _text(latest_terminal.get("label")) if latest_terminal else None,
            "latest_terminal_reason_code": _text(latest_terminal.get("reason_code")) if latest_terminal else None,
            "handoff_gate_allowed": flow_state == "handoff_required",
        },
        "created_at": datetime.now(UTC).replace(microsecond=0).isoformat(),
        "private_boundary": {
            "session_refs": "private_ref_only",
            "raw_prompts": "not_committed",
            "raw_transcripts": "not_committed",
            "host_paths": "not_committed",
            "provider_payloads": "not_committed",
            "model_routes": "not_committed",
            "raw_runtime_output": "not_committed",
        },
        "safety_boundary": {
            "registry_evidence_written": False,
            "speculoos_executor_spawned": False,
            "speculoos_host_session_spawned": False,
            "speculoos_shell_command_executed": False,
            "speculoos_provider_call_performed": False,
            "branch_pushed": False,
            "pull_request_opened": False,
            "merge_performed": False,
            "release_performed": False,
        },
    }
    if not blockers and not dry_run:
        assert registry_path is not None
        registry_record["safety_boundary"]["registry_evidence_written"] = True
        registry_path.parent.mkdir(parents=True, exist_ok=True)
        registry_path.write_text(json.dumps(registry_record, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    checks.append(_check("manege_worker_registry_write_gate", "passed" if confirm_registry else "info", "--confirm-registry" if confirm_registry else "dry-run by default"))
    checks.append(
        _check(
            "manege_worker_registry_attempt_count",
            "passed" if attempt_items else "blocked",
            str(len(attempt_items)),
        )
    )
    checks.append(
        _check(
            "manege_worker_registry_handoff_gate",
            "passed" if registry_record["flow"]["handoff_gate_allowed"] else "info",
            registry_record["flow"]["state"],
        )
    )
    facts["manege_worker_registry_dry_run"] = "true" if dry_run else "false"
    facts["manege_worker_registry_attempts"] = str(len(attempt_items))
    facts["manege_worker_registry_flow_state"] = flow_state

    report.update(
        {
            "status": "blocked" if blockers else "planned" if dry_run else "registry_ready",
            "dry_run": dry_run,
            "registry_id": registry_id,
            "lane": registry_record["lane"],
            "manifest": registry_record["manifest"],
            "head_sha": registry_record["head_sha"],
            "attempts": attempt_items,
            "flow": registry_record["flow"],
            "worker_registry_evidence_file": registry_display,
            "write_boundary": {
                "registry_evidence_written": bool(not blockers and not dry_run),
                "speculoos_executor_spawned": False,
                "speculoos_host_session_spawned": False,
                "speculoos_shell_command_executed": False,
                "speculoos_provider_call_performed": False,
                "branch_pushed": False,
                "pull_request_opened": False,
                "merge_performed": False,
                "release_performed": False,
                "external_calls": False,
            },
        }
    )
    emit_report(report, bool(getattr(args, "json", False)))
    return 1 if blockers else 0


def _manege_handoff(args: Namespace) -> int:
    report, facts, warnings, blockers, checks = _base_report(args, "manege handoff")
    repo_root = Path(report["repo"])
    raw_manifest = _text(getattr(args, "lane_manifest", None))
    if not raw_manifest:
        blockers.append("manege handoff needs --lane-manifest")
    manifest_path = _lane_manifest_path(repo_root, raw_manifest, blockers) if raw_manifest else None
    manifest = _load_json_mapping(manifest_path, "lane manifest", blockers) if manifest_path and not blockers else None
    worktree_root = _worktree_root_from_manifest_path(manifest_path, blockers) if manifest_path and not blockers else None

    handoff_id = _text(getattr(args, "handoff_id", None)) or "lane-handoff"
    if not _safe_id(handoff_id):
        blockers.append("manege handoff needs safe --handoff-id")
    compagnon = _text(getattr(args, "compagnon", None))
    if not compagnon:
        blockers.append("manege handoff needs --compagnon")
    objective = _bounded_text(getattr(args, "objective", None), "--objective", blockers, required=True, max_length=240)
    context_refs = _bounded_text_list(getattr(args, "context_ref", []), "--context-ref", blockers, max_items=20, max_length=240)
    validation_commands = _bounded_text_list(getattr(args, "validations", []), "--validation", blockers, max_items=20, max_length=300)
    expected_outputs = _bounded_text_list(getattr(args, "expected_output", []), "--expected-output", blockers, max_items=12, max_length=240)
    allowed_paths = _bounded_text_list(getattr(args, "allowed_paths", []), "--allowed-path", blockers, max_items=30, max_length=200)
    for path in allowed_paths:
        _validate_relative_path(path, "--allowed-path", blockers)

    max_changed_files = _positive_int(getattr(args, "max_changed_files", None)) or 100
    confirm_handoff = bool(getattr(args, "confirm_handoff", False))
    dry_run = bool(getattr(args, "dry_run", False)) or not confirm_handoff
    if confirm_handoff and getattr(args, "dry_run", False):
        warnings.append("--dry-run was supplied with --confirm-handoff; no evidence will be written")

    lane: dict[str, Any] = {}
    evidence_dir = ""
    if manifest:
        if manifest.get("kind") != "manege_lane_manifest":
            blockers.append("lane manifest kind must be manege_lane_manifest")
        lane_value = manifest.get("lane")
        if not isinstance(lane_value, dict):
            blockers.append("lane manifest needs lane mapping")
        else:
            lane = lane_value
        evidence_dir = _text(manifest.get("evidence_dir"))
        if not evidence_dir:
            blockers.append("lane manifest needs evidence_dir")
        else:
            _validate_relative_path(evidence_dir, "lane manifest evidence_dir", blockers)
    if worktree_root and not (worktree_root / ".git").exists():
        try:
            _git_output(worktree_root, "rev-parse", "--is-inside-work-tree")
        except subprocess.CalledProcessError:
            blockers.append("lane worktree is not a git worktree")

    executor_profile = _manege_compagnon_gate(
        args,
        report["task"],
        dry_run=dry_run,
        command_count=0,
        blockers=blockers,
        warnings=warnings,
        checks=checks,
        facts=facts,
    )
    adapter_key = _text(executor_profile.get("adapter_key") if executor_profile else None)
    permission_tier = _text(executor_profile.get("permission_tier") if executor_profile else None)
    if adapter_key == "local-command" or permission_tier == "local_command":
        blockers.append("manege handoff is for non-local agent_handoff Compagnon adapters; use manege run for local-command")
        checks.append(_check("manege_handoff_adapter_kind", "blocked", adapter_key or "missing"))
    elif adapter_key:
        checks.append(_check("manege_handoff_adapter_kind", "passed", adapter_key))
    if permission_tier and permission_tier != "agent_handoff":
        blockers.append("manege handoff requires a Compagnon with permission_tier agent_handoff")

    changed_files: list[str] = []
    lane_head_sha = ""
    if worktree_root and not blockers:
        changed_files = _changed_files(worktree_root)
        if len(changed_files) > max_changed_files:
            blockers.append(f"changed files exceed --max-changed-files: {len(changed_files)}")
        try:
            lane_head_sha = _git_output(worktree_root, "rev-parse", "HEAD")
        except subprocess.CalledProcessError:
            blockers.append("lane worktree HEAD is not resolvable for handoff")

    evidence_path = worktree_root / evidence_dir / f"handoff-{handoff_id}.json" if worktree_root and evidence_dir else None
    evidence_display = _lane_handoff_evidence_display(raw_manifest, handoff_id, _text(lane.get("id"))) if raw_manifest else None
    handoff_request = {
        "objective": objective or None,
        "context_refs": context_refs,
        "allowed_paths": allowed_paths,
        "validations": validation_commands,
        "expected_outputs": expected_outputs,
    }
    handoff_record = {
        "schema_version": "0.1",
        "kind": "manege_compagnon_handoff_evidence",
        "handoff_id": handoff_id,
        "status": "planned" if dry_run else "handoff_ready",
        "task": report["task"],
        "lane": lane,
        "manifest": raw_manifest or None,
        "head_sha": lane_head_sha or None,
        "request": handoff_request,
        "executor_profile": executor_profile,
        "changed_files": changed_files,
        "limits": {
            "max_changed_files": max_changed_files,
        },
        "created_at": datetime.now(UTC).replace(microsecond=0).isoformat(),
        "private_boundary": {
            "committed_command_material": False,
            "transcript": "private_ref_only",
            "host_runtime_details": "operator_local_only",
            "worker_output_role": "evidence",
        },
        "safety_boundary": {
            "evidence_written": False,
            "executor_spawned": False,
            "host_session_spawned": False,
            "shell_command_executed": False,
            "branch_pushed": False,
            "pull_request_opened": False,
            "merge_performed": False,
            "release_performed": False,
            "provider_call_performed": False,
        },
    }
    if not blockers and not dry_run:
        assert evidence_path is not None
        handoff_record["safety_boundary"]["evidence_written"] = True
        evidence_path.parent.mkdir(parents=True, exist_ok=True)
        evidence_path.write_text(json.dumps(handoff_record, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    checks.append(_check("manege_handoff_write_gate", "passed" if confirm_handoff else "info", "--confirm-handoff" if confirm_handoff else "dry-run by default"))
    checks.append(_check("manege_handoff_no_executor_launch", "passed", "handoff evidence only"))
    facts["manege_handoff_dry_run"] = "true" if dry_run else "false"
    facts["manege_handoff_compagnon"] = compagnon or "missing"
    facts["manege_handoff_changed_files"] = str(len(changed_files))
    report.update(
        {
            "status": "blocked" if blockers else "planned" if dry_run else "handoff_ready",
            "dry_run": dry_run,
            "lane_manifest": raw_manifest or None,
            "worktree_path": str(worktree_root) if worktree_root else None,
            "handoff_id": handoff_id,
            "head_sha": lane_head_sha or None,
            "handoff_request": handoff_request,
            "executor_profile": executor_profile,
            "changed_files": changed_files,
            "evidence_file": evidence_display,
            "write_boundary": {
                "evidence_written": bool(not blockers and not dry_run),
                "executor_spawned": False,
                "host_session_spawned": False,
                "shell_command_executed": False,
                "branch_pushed": False,
                "pull_request_opened": False,
                "merge_performed": False,
                "release_performed": False,
                "external_calls": False,
                "provider_call_performed": False,
            },
        }
    )
    emit_report(report, bool(getattr(args, "json", False)))
    return 1 if blockers else 0


def _manege_handoff_gate(args: Namespace) -> int:
    report, facts, warnings, blockers, checks = _base_report(args, "manege handoff-gate")
    repo_root = Path(report["repo"])
    raw_registry = _text(getattr(args, "worker_registry_evidence", None))
    if not raw_registry:
        blockers.append("manege handoff-gate needs --worker-registry-evidence")
    registry_path = _lane_worker_registry_evidence_path(repo_root, raw_registry, blockers) if raw_registry else None
    registry_evidence = _load_json_mapping(registry_path, "worker registry evidence", blockers) if registry_path and not blockers else None
    registry = (
        _worker_registry_from_evidence(
            registry_evidence,
            "worker registry evidence",
            blockers,
            raw_evidence=raw_registry,
        )
        if registry_evidence
        else None
    )
    if registry:
        registry_task = _text(registry.get("task"))
        if report["task"] and registry_task and report["task"] != registry_task:
            blockers.append("worker registry evidence task must match --task")
        elif not report["task"] and registry_task:
            report["task"] = registry_task

    raw_manifest = _text(getattr(args, "lane_manifest", None))
    if not raw_manifest:
        blockers.append("manege handoff-gate needs --lane-manifest")
    manifest_path = _lane_manifest_path(repo_root, raw_manifest, blockers) if raw_manifest else None
    manifest = _load_json_mapping(manifest_path, "lane manifest", blockers) if manifest_path and not blockers else None
    worktree_root = _worktree_root_from_manifest_path(manifest_path, blockers) if manifest_path and not blockers else None

    handoff_id = _text(getattr(args, "handoff_id", None)) or "lane-handoff"
    if not _safe_id(handoff_id):
        blockers.append("manege handoff-gate needs safe --handoff-id")
    compagnon = _text(getattr(args, "compagnon", None))
    if not compagnon:
        blockers.append("manege handoff-gate needs --compagnon")
    objective = _bounded_text(getattr(args, "objective", None), "--objective", blockers, required=True, max_length=240)
    context_refs = _bounded_text_list(getattr(args, "context_ref", []), "--context-ref", blockers, max_items=20, max_length=240)
    validation_commands = _bounded_text_list(getattr(args, "validations", []), "--validation", blockers, max_items=20, max_length=300)
    expected_outputs = _bounded_text_list(getattr(args, "expected_output", []), "--expected-output", blockers, max_items=12, max_length=240)
    allowed_paths = _bounded_text_list(getattr(args, "allowed_paths", []), "--allowed-path", blockers, max_items=30, max_length=200)
    for path in allowed_paths:
        _validate_relative_path(path, "--allowed-path", blockers)

    max_changed_files = _positive_int(getattr(args, "max_changed_files", None)) or 100
    confirm_handoff_gate = bool(getattr(args, "confirm_handoff_gate", False))
    dry_run = bool(getattr(args, "dry_run", False)) or not confirm_handoff_gate
    if confirm_handoff_gate and getattr(args, "dry_run", False):
        warnings.append("--dry-run was supplied with --confirm-handoff-gate; no evidence will be written")

    lane: dict[str, Any] = {}
    evidence_dir = ""
    if manifest:
        if manifest.get("kind") != "manege_lane_manifest":
            blockers.append("lane manifest kind must be manege_lane_manifest")
        lane_value = manifest.get("lane")
        if not isinstance(lane_value, dict):
            blockers.append("lane manifest needs lane mapping")
        else:
            lane = lane_value
        evidence_dir = _text(manifest.get("evidence_dir"))
        if not evidence_dir:
            blockers.append("lane manifest needs evidence_dir")
        else:
            _validate_relative_path(evidence_dir, "lane manifest evidence_dir", blockers)
    if worktree_root and not (worktree_root / ".git").exists():
        try:
            _git_output(worktree_root, "rev-parse", "--is-inside-work-tree")
        except subprocess.CalledProcessError:
            blockers.append("lane worktree is not a git worktree")

    executor_profile = _manege_compagnon_gate(
        args,
        report["task"],
        dry_run=dry_run,
        command_count=0,
        blockers=blockers,
        warnings=warnings,
        checks=checks,
        facts=facts,
    )
    adapter_key = _text(executor_profile.get("adapter_key") if executor_profile else None)
    permission_tier = _text(executor_profile.get("permission_tier") if executor_profile else None)
    if adapter_key == "local-command" or permission_tier == "local_command":
        blockers.append("manege handoff-gate is for non-local agent_handoff Compagnon adapters; use manege run for local-command")
        checks.append(_check("manege_handoff_gate_adapter_kind", "blocked", adapter_key or "missing"))
    elif adapter_key:
        checks.append(_check("manege_handoff_gate_adapter_kind", "passed", adapter_key))
    if permission_tier and permission_tier != "agent_handoff":
        blockers.append("manege handoff-gate requires a Compagnon with permission_tier agent_handoff")

    changed_files: list[str] = []
    lane_head_sha = ""
    if worktree_root and not blockers:
        changed_files = _changed_files(worktree_root)
        if len(changed_files) > max_changed_files:
            blockers.append(f"changed files exceed --max-changed-files: {len(changed_files)}")
        try:
            lane_head_sha = _git_output(worktree_root, "rev-parse", "HEAD")
        except subprocess.CalledProcessError:
            blockers.append("lane worktree HEAD is not resolvable for handoff-gate")

    registry_summary = None
    if registry:
        flow = registry.get("flow") if isinstance(registry.get("flow"), dict) else {}
        registry_state = _text(flow.get("state"))
        if registry_state != "handoff_required":
            blockers.append(f"worker registry flow state must be handoff_required before handoff-gate (got {registry_state or 'missing'})")
        if flow.get("handoff_gate_allowed") is not True:
            blockers.append("worker registry evidence must allow handoff-gate")
        registry_lane = registry.get("lane") if isinstance(registry.get("lane"), dict) else {}
        if _text(registry_lane.get("id")) and _text(lane.get("id")) and _text(registry_lane.get("id")) != _text(lane.get("id")):
            blockers.append("worker registry evidence lane id must match lane manifest")
        if _text(registry_lane.get("branch")) and _text(lane.get("branch")) and _text(registry_lane.get("branch")) != _text(lane.get("branch")):
            blockers.append("worker registry evidence lane branch must match lane manifest")
        if _text(registry.get("manifest")) and raw_manifest and _text(registry.get("manifest")) != raw_manifest:
            blockers.append("worker registry evidence manifest must match --lane-manifest")
        registry_head_sha = _text(registry.get("head_sha")).lower()
        if registry_head_sha and lane_head_sha and registry_head_sha != lane_head_sha.lower():
            blockers.append("lane worktree HEAD must match worker registry head_sha before handoff-gate")

        attempts = registry.get("attempts") if isinstance(registry.get("attempts"), list) else []
        existing_handoff_ids = {_text(item.get("handoff_id")) for item in attempts if isinstance(item, dict) and _text(item.get("handoff_id"))}
        existing_launch_ids = {_text(item.get("launch_id")) for item in attempts if isinstance(item, dict) and _text(item.get("launch_id"))}
        if handoff_id in existing_handoff_ids or handoff_id in existing_launch_ids:
            blockers.append("manege handoff-gate needs a new --handoff-id that does not reuse an existing registry handoff or launch id")

        registry_summary = {
            "source_worker_registry_evidence": raw_registry or None,
            "flow_state": registry_state or None,
            "next_action": _text(flow.get("next_action")) or None,
            "attempt_count": flow.get("attempt_count"),
            "latest_terminal_attempt_label": _text(flow.get("latest_terminal_attempt_label")) or None,
            "latest_terminal_reason_code": _text(flow.get("latest_terminal_reason_code")) or None,
        }

    evidence_path = worktree_root / evidence_dir / f"handoff-{handoff_id}.json" if worktree_root and evidence_dir else None
    evidence_display = _lane_handoff_evidence_display(raw_manifest, handoff_id, _text(lane.get("id"))) if raw_manifest else None
    handoff_request = {
        "objective": objective or None,
        "context_refs": context_refs,
        "allowed_paths": allowed_paths,
        "validations": validation_commands,
        "expected_outputs": expected_outputs,
    }
    handoff_record = {
        "schema_version": "0.1",
        "kind": "manege_compagnon_handoff_evidence",
        "handoff_id": handoff_id,
        "status": "planned" if dry_run else "handoff_ready",
        "task": report["task"],
        "lane": lane,
        "manifest": raw_manifest or None,
        "head_sha": lane_head_sha or None,
        "request": handoff_request,
        "executor_profile": executor_profile,
        "changed_files": changed_files,
        "limits": {
            "max_changed_files": max_changed_files,
        },
        "created_at": datetime.now(UTC).replace(microsecond=0).isoformat(),
        "private_boundary": {
            "committed_command_material": False,
            "transcript": "private_ref_only",
            "host_runtime_details": "operator_local_only",
            "worker_output_role": "evidence",
        },
        "safety_boundary": {
            "evidence_written": False,
            "executor_spawned": False,
            "host_session_spawned": False,
            "shell_command_executed": False,
            "branch_pushed": False,
            "pull_request_opened": False,
            "merge_performed": False,
            "release_performed": False,
            "provider_call_performed": False,
        },
        "handoff_gate": {
            "source": "worker_registry",
            "allowed": bool(not blockers and not dry_run),
            "required_flow_state": "handoff_required",
            "registry_state": _text(registry_summary.get("flow_state")) if registry_summary else None,
        },
    }
    if registry_summary:
        handoff_record["worker_registry"] = registry_summary
    if not blockers and not dry_run:
        assert evidence_path is not None
        handoff_record["safety_boundary"]["evidence_written"] = True
        handoff_record["handoff_gate"]["allowed"] = True
        evidence_path.parent.mkdir(parents=True, exist_ok=True)
        evidence_path.write_text(json.dumps(handoff_record, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    checks.append(_check("manege_handoff_gate_write_gate", "passed" if confirm_handoff_gate else "info", "--confirm-handoff-gate" if confirm_handoff_gate else "dry-run by default"))
    checks.append(_check("manege_handoff_gate_no_executor_launch", "passed", "handoff evidence only"))
    facts["manege_handoff_gate_dry_run"] = "true" if dry_run else "false"
    facts["manege_handoff_gate_compagnon"] = compagnon or "missing"
    facts["manege_handoff_gate_changed_files"] = str(len(changed_files))
    if registry_summary:
        facts["manege_handoff_gate_registry_state"] = _text(registry_summary.get("flow_state")) or "missing"
    report.update(
        {
            "status": "blocked" if blockers else "planned" if dry_run else "handoff_ready",
            "dry_run": dry_run,
            "lane_manifest": raw_manifest or None,
            "worktree_path": str(worktree_root) if worktree_root else None,
            "handoff_id": handoff_id,
            "head_sha": lane_head_sha or None,
            "handoff_request": handoff_request,
            "executor_profile": executor_profile,
            "changed_files": changed_files,
            "worker_registry": registry_summary,
            "handoff_gate": handoff_record["handoff_gate"],
            "evidence_file": evidence_display,
            "write_boundary": {
                "evidence_written": bool(not blockers and not dry_run),
                "executor_spawned": False,
                "host_session_spawned": False,
                "shell_command_executed": False,
                "branch_pushed": False,
                "pull_request_opened": False,
                "merge_performed": False,
                "release_performed": False,
                "external_calls": False,
                "provider_call_performed": False,
            },
        }
    )
    emit_report(report, bool(getattr(args, "json", False)))
    return 1 if blockers else 0


def _manege_launch(args: Namespace) -> int:
    report, facts, warnings, blockers, checks = _base_report(args, "manege launch")
    repo_root = Path(report["repo"])
    raw_handoff = _text(getattr(args, "handoff_evidence", None))
    if not raw_handoff:
        blockers.append("manege launch needs --handoff-evidence")
    handoff_path = _lane_handoff_evidence_path(repo_root, raw_handoff, blockers) if raw_handoff else None
    handoff = _load_json_mapping(handoff_path, "handoff evidence", blockers) if handoff_path and not blockers else None

    launch_id = _text(getattr(args, "launch_id", None)) or "lane-launch"
    if not _safe_id(launch_id):
        blockers.append("manege launch needs safe --launch-id")
    compagnon = _text(getattr(args, "compagnon", None))
    if not compagnon:
        blockers.append("manege launch needs --compagnon")
    boussole_profile = _text(getattr(args, "boussole_profile", None))
    if not boussole_profile:
        blockers.append("manege launch needs --boussole-profile")
    runtime_step = _text(getattr(args, "runtime_step", None)) or "implementation_handoff"
    boussole_evidence = _text(getattr(args, "boussole_evidence_file", None))
    require_runtime_gate = bool(getattr(args, "require_runtime_gate", False))
    require_available = bool(getattr(args, "require_compagnon_available", False))
    if require_runtime_gate and not boussole_evidence:
        blockers.append("manege launch needs --boussole-evidence when --require-runtime-gate is set")
    max_changed_files = _positive_int(getattr(args, "max_changed_files", None)) or 100
    expected_head_sha = _text(getattr(args, "expected_head_sha", None))
    if expected_head_sha and not SHA_RE.fullmatch(expected_head_sha):
        blockers.append("--expected-head-sha must be a 40-character SHA")

    confirm_launch = bool(getattr(args, "confirm_launch", False))
    dry_run = bool(getattr(args, "dry_run", False)) or not confirm_launch
    if confirm_launch and getattr(args, "dry_run", False):
        warnings.append("--dry-run was supplied with --confirm-launch; no launch evidence will be written")

    lane: dict[str, str] = {"id": "unknown", "task": "", "branch": ""}
    handoff_task = ""
    handoff_status = ""
    handoff_id = ""
    handoff_head_sha = ""
    handoff_profile: dict[str, Any] = {}
    handoff_request: dict[str, Any] = {}
    changed_files: list[str] = []
    raw_manifest = ""
    manifest: dict[str, Any] | None = None
    worktree_root: Path | None = None
    current_head_sha = ""

    if handoff:
        if handoff.get("kind") != "manege_compagnon_handoff_evidence":
            blockers.append("handoff evidence kind must be manege_compagnon_handoff_evidence")
        handoff_status = _text(handoff.get("status"))
        if handoff_status != "handoff_ready":
            blockers.append("handoff evidence status must be handoff_ready before launch")
        handoff_id = _text(handoff.get("handoff_id"))
        if not _safe_id(handoff_id):
            blockers.append("handoff evidence needs safe handoff_id")
        handoff_task = _text(handoff.get("task"))
        if report["task"] and handoff_task and report["task"] != handoff_task:
            blockers.append("handoff evidence task must match --task")
        elif not report["task"] and handoff_task:
            report["task"] = handoff_task

        lane = _lane_from_run_evidence(handoff, "handoff evidence", blockers)
        handoff_head_sha = _text(handoff.get("head_sha"))
        if not SHA_RE.fullmatch(handoff_head_sha):
            blockers.append("handoff evidence head_sha must be a 40-character SHA")
        if expected_head_sha and handoff_head_sha and expected_head_sha != handoff_head_sha:
            blockers.append("handoff evidence head_sha must match --expected-head-sha")

        profile_value = handoff.get("executor_profile")
        if not isinstance(profile_value, dict):
            blockers.append("handoff evidence needs executor_profile mapping")
        else:
            handoff_profile = profile_value
        request_value = handoff.get("request")
        if isinstance(request_value, dict):
            handoff_request = request_value
        else:
            blockers.append("handoff evidence needs request mapping")
        changed_files = _changed_files_from_evidence(handoff.get("changed_files"), "handoff evidence", blockers)
        if len(changed_files) > max_changed_files:
            blockers.append(f"handoff changed files exceed --max-changed-files: {len(changed_files)}")

        safety = handoff.get("safety_boundary")
        if not isinstance(safety, dict):
            blockers.append("handoff evidence needs safety_boundary mapping")
        else:
            for key in ("executor_spawned", "host_session_spawned", "provider_call_performed"):
                if bool(safety.get(key)):
                    blockers.append(f"handoff evidence safety_boundary.{key} must be false before launch")

        raw_manifest = _text(handoff.get("manifest"))
        if not raw_manifest:
            blockers.append("handoff evidence needs manifest path")
        else:
            manifest_path = _lane_manifest_path(repo_root, raw_manifest, blockers)
            if manifest_path:
                manifest = _load_json_mapping(manifest_path, "lane manifest", blockers)
                worktree_root = _worktree_root_from_manifest_path(manifest_path, blockers)
        if manifest:
            if manifest.get("kind") != "manege_lane_manifest":
                blockers.append("lane manifest kind must be manege_lane_manifest")
            manifest_lane = manifest.get("lane")
            if not isinstance(manifest_lane, dict):
                blockers.append("lane manifest needs lane mapping")
            else:
                manifest_lane_id = _text(manifest_lane.get("id"))
                manifest_lane_branch = _text(manifest_lane.get("branch"))
                if manifest_lane_id and manifest_lane_id != lane["id"]:
                    blockers.append("lane manifest id must match handoff evidence lane id")
                if manifest_lane_branch and manifest_lane_branch != lane["branch"]:
                    blockers.append("lane manifest branch must match handoff evidence lane branch")
        if worktree_root and not blockers:
            try:
                _git_output(worktree_root, "rev-parse", "--is-inside-work-tree")
                current_head_sha = _git_output(worktree_root, "rev-parse", "HEAD")
            except subprocess.CalledProcessError:
                blockers.append("lane worktree HEAD is not resolvable for launch")
            if current_head_sha and handoff_head_sha and current_head_sha != handoff_head_sha:
                blockers.append("lane worktree HEAD must match handoff evidence head_sha before launch")

    executor_profile = _manege_compagnon_gate(
        args,
        report["task"],
        dry_run=dry_run,
        command_count=0,
        blockers=blockers,
        warnings=warnings,
        checks=checks,
        facts=facts,
    )
    adapter_key = _text(executor_profile.get("adapter_key") if executor_profile else None)
    permission_tier = _text(executor_profile.get("permission_tier") if executor_profile else None)
    handoff_compagnon = _text(handoff_profile.get("compagnon"))
    handoff_mode = _text(handoff_profile.get("mode"))
    handoff_boussole = _text(handoff_profile.get("boussole_profile"))
    handoff_adapter = _text(handoff_profile.get("adapter_key"))
    handoff_permission = _text(handoff_profile.get("permission_tier"))
    mode = _text(getattr(args, "compagnon_mode", None)) or "implementation_handoff"
    if handoff_compagnon and compagnon and handoff_compagnon != compagnon:
        blockers.append("handoff evidence Compagnon must match --compagnon")
    if handoff_mode and handoff_mode != mode:
        blockers.append("handoff evidence Compagnon mode must match --compagnon-mode")
    if handoff_boussole and boussole_profile and handoff_boussole != boussole_profile:
        blockers.append("handoff evidence Boussole profile must match --boussole-profile")
    if handoff_adapter and adapter_key and handoff_adapter != adapter_key:
        blockers.append("handoff evidence adapter must match resolved Compagnon adapter")
    if handoff_permission and handoff_permission != "agent_handoff":
        blockers.append("handoff evidence must use an agent_handoff Compagnon")
    if permission_tier and permission_tier != "agent_handoff":
        blockers.append("manege launch requires a Compagnon with permission_tier agent_handoff")
    if adapter_key == "local-command" or permission_tier == "local_command":
        blockers.append("manege launch is for non-local agent_handoff adapters; use manege run for local-command")
        checks.append(_check("manege_launch_adapter_kind", "blocked", adapter_key or "missing"))
    elif adapter_key:
        checks.append(_check("manege_launch_adapter_kind", "passed", adapter_key))

    runtime_gate_report: dict[str, Any] | None = None
    if boussole_evidence or require_runtime_gate:
        runtime_gate_report = collect_runtime_gate_check(
            Namespace(
                repo=getattr(args, "repo", "."),
                base=getattr(args, "base", "dev"),
                repo_slug=getattr(args, "repo_slug", None),
                task=report["task"],
                step=runtime_step,
                mode=mode,
                boussole_profile=boussole_profile,
                compagnon=compagnon,
                boussole_evidence_file=boussole_evidence,
                boussole_config_file=getattr(args, "boussole_config_file", None),
                compagnonnage_config_file=getattr(args, "config_file", None),
                require_executor_available=require_available,
                json=True,
            )
        )
        gate_blockers = list(runtime_gate_report.get("blockers", []))
        blockers.extend(f"runtime gate: {item}" for item in gate_blockers)
        checks.append(
            _check(
                "manege_launch_runtime_gate",
                "blocked" if gate_blockers else "passed",
                runtime_gate_report.get("status", "unknown"),
            )
        )
    runtime_gate_evidence = _runtime_gate_summary(runtime_gate_report)

    launch_path = handoff_path.with_name(f"launch-{launch_id}.json") if handoff_path else None
    launch_display = _lane_launch_evidence_display(raw_handoff, launch_id) if raw_handoff else None
    launch_record = {
        "schema_version": "0.1",
        "kind": "manege_compagnon_launch_evidence",
        "launch_id": launch_id,
        "status": "planned" if dry_run else "launch_ready",
        "task": report["task"],
        "handoff_evidence": raw_handoff or None,
        "handoff_id": handoff_id or None,
        "lane": lane,
        "manifest": raw_manifest or None,
        "head_sha": handoff_head_sha or None,
        "current_head_sha": current_head_sha or None,
        "request": handoff_request,
        "executor_profile": executor_profile,
        "handoff_executor_profile": handoff_profile,
        "runtime_gate": runtime_gate_evidence,
        "changed_files": changed_files,
        "limits": {
            "max_changed_files": max_changed_files,
        },
        "created_at": datetime.now(UTC).replace(microsecond=0).isoformat(),
        "private_boundary": {
            "committed_command_material": False,
            "transcript": "private_ref_only",
            "host_runtime_details": "operator_local_only",
            "worker_output_role": "evidence",
        },
        "launch_policy": {
            "runtime_backend": adapter_key or None,
            "launch_authorized": bool(not blockers and not dry_run),
            "operator_action_required": True,
            "external_worker_output_expected": "private_ref_only",
            "next_evidence": "worker output and changed files must be reviewed separately before lane run/integration",
        },
        "safety_boundary": {
            "launch_evidence_written": False,
            "executor_spawned": False,
            "host_session_spawned": False,
            "shell_command_executed": False,
            "branch_pushed": False,
            "pull_request_opened": False,
            "merge_performed": False,
            "release_performed": False,
            "provider_call_performed": False,
        },
    }
    if not blockers and not dry_run:
        assert launch_path is not None
        launch_record["safety_boundary"]["launch_evidence_written"] = True
        launch_path.parent.mkdir(parents=True, exist_ok=True)
        launch_path.write_text(json.dumps(launch_record, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    checks.append(_check("manege_launch_write_gate", "passed" if confirm_launch else "info", "--confirm-launch" if confirm_launch else "dry-run by default"))
    checks.append(_check("manege_launch_no_executor_spawn", "passed", "launch authorization evidence only"))
    facts["manege_launch_dry_run"] = "true" if dry_run else "false"
    facts["manege_launch_compagnon"] = compagnon or "missing"
    facts["manege_launch_adapter"] = adapter_key or "missing"
    facts["manege_launch_changed_files"] = str(len(changed_files))
    if boussole_profile:
        facts["manege_launch_boussole_profile"] = boussole_profile

    report.update(
        {
            "status": "blocked" if blockers else "planned" if dry_run else "launch_ready",
            "dry_run": dry_run,
            "handoff_evidence": raw_handoff or None,
            "launch_id": launch_id,
            "lane": lane,
            "manifest": raw_manifest or None,
            "worktree_path": str(worktree_root) if worktree_root else None,
            "head_sha": handoff_head_sha or None,
            "current_head_sha": current_head_sha or None,
            "executor_profile": executor_profile,
            "handoff_executor_profile": handoff_profile,
            "runtime_gate": runtime_gate_evidence,
            "changed_files": changed_files,
            "launch_evidence_file": launch_display,
            "launch_policy": launch_record["launch_policy"],
            "write_boundary": {
                "launch_evidence_written": bool(not blockers and not dry_run),
                "executor_spawned": False,
                "host_session_spawned": False,
                "shell_command_executed": False,
                "branch_pushed": False,
                "pull_request_opened": False,
                "merge_performed": False,
                "release_performed": False,
                "external_calls": False,
                "provider_call_performed": False,
            },
        }
    )
    emit_report(report, bool(getattr(args, "json", False)))
    return 1 if blockers else 0


def _runtime_adapter_contract(
    backend_key: str,
    executor_profile: dict[str, Any],
    blockers: list[str],
) -> dict[str, Any] | None:
    contract = MANEGE_RUNTIME_ADAPTER_CONTRACTS.get(backend_key)
    if not contract:
        blockers.append("runtime adapter backend must be supported")
        return None

    resolved = {
        **contract,
        "supported_compagnons": list(contract["supported_compagnons"]),
    }
    profile_adapter = _text(executor_profile.get("adapter_key"))
    profile_compagnon = _text(executor_profile.get("compagnon"))
    profile_permission = _text(executor_profile.get("permission_tier"))
    if not profile_adapter:
        blockers.append("runtime adapter requires launch executor_profile.adapter_key")
    elif profile_adapter != backend_key:
        blockers.append("runtime adapter backend must match launch executor_profile.adapter_key")
    if not profile_compagnon:
        blockers.append("runtime adapter requires launch executor_profile.compagnon")
    elif profile_compagnon not in resolved["supported_compagnons"]:
        blockers.append("runtime adapter backend must support the launch Compagnon")
    if not profile_permission:
        blockers.append("runtime adapter requires launch executor_profile.permission_tier")
    elif profile_permission != "agent_handoff":
        blockers.append("runtime adapter requires launch executor_profile.permission_tier agent_handoff")
    return resolved


def _runtime_command_profile_contract(
    profile_key: str,
    backend_key: str,
    executor_profile: dict[str, Any],
    blockers: list[str],
) -> dict[str, Any] | None:
    if not profile_key:
        return None
    contract = MANEGE_RUNTIME_COMMAND_PROFILE_CONTRACTS.get(profile_key)
    if not contract:
        blockers.append("--command-profile must be supported")
        return None
    resolved = {
        **contract,
        "supported_compagnons": list(contract["supported_compagnons"]),
    }
    contract_backend = _text(resolved.get("backend"))
    if backend_key and contract_backend != backend_key:
        blockers.append("--command-profile must match the launch runtime backend")
    profile_compagnon = _text(executor_profile.get("compagnon"))
    if profile_compagnon and profile_compagnon not in resolved["supported_compagnons"]:
        blockers.append("--command-profile must support the launch Compagnon")
    return resolved


def _runtime_private_ref_segment(value: str, fallback: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._/-]+", "-", value.strip("/"))
    cleaned = re.sub(r"/+", "/", cleaned).strip("/.-")
    return cleaned or fallback


def _default_runtime_profile_private_ref(
    repo_slug: str,
    task: str,
    lane: dict[str, str],
    invoke_id: str,
    profile_contract: dict[str, Any],
    suffix_key: str,
) -> str:
    repo_part = _runtime_private_ref_segment(repo_slug, "repo")
    task_part = _runtime_private_ref_segment(task, "task")
    lane_part = _runtime_private_ref_segment(_text(lane.get("id")), "lane")
    invoke_part = _runtime_private_ref_segment(invoke_id, "invoke")
    profile_part = _runtime_private_ref_segment(_text(profile_contract.get("key")), "profile")
    suffix_part = _runtime_private_ref_segment(_text(profile_contract.get(suffix_key)), "ref")
    return f"openclaw-private://runtime/{repo_part}/{task_part}/{lane_part}/{invoke_part}/{profile_part}/{suffix_part}"


def _runtime_profile_launcher_command(
    *,
    profile_contract: dict[str, Any],
    profile_runner: str,
    raw_launch: str,
    task: str,
    lane: dict[str, str],
    invoke_id: str,
    backend_key: str,
    operator_command_ref: str,
    private_output_ref: str,
    profile_session_ref: str,
    model_selector: str,
    blockers: list[str],
) -> str:
    try:
        runner_argv = shlex.split(profile_runner)
    except ValueError as exc:
        blockers.append(f"--profile-runner must parse as argv: {exc}")
        return ""
    if not runner_argv:
        blockers.append("--profile-runner must parse as argv")
        return ""
    argv = runner_argv + [
        "--contract",
        _text(profile_contract.get("launcher_contract")) or MANEGE_RUNTIME_PROFILE_LAUNCHER_CONTRACT,
        "--profile",
        _text(profile_contract.get("key")),
        "--backend",
        backend_key,
        "--launch-evidence",
        raw_launch,
        "--task",
        task or "task",
        "--lane",
        _text(lane.get("id")) or "lane",
        "--invoke-id",
        invoke_id,
        "--operator-command-ref",
        operator_command_ref,
        "--private-output-ref",
        private_output_ref,
    ]
    if profile_session_ref:
        argv.extend(["--session-ref", profile_session_ref])
    if model_selector:
        argv.extend(["--model-selector", model_selector])
    return shlex.join(argv)


def _runtime_command_model_selector(
    command: str,
    *,
    command_profile: bool,
    expected_selector: str,
    blockers: list[str],
) -> None:
    """Require the verified selector to cross the private runtime boundary."""
    if not expected_selector:
        blockers.append("role-bound runtime command needs a verified model selector")
        return
    try:
        argv = shlex.split(command)
    except ValueError as exc:
        blockers.append(f"role-bound runtime command must parse as argv: {exc}")
        return
    option = "--model-selector" if command_profile else "--model"
    values: list[str] = []
    for index, item in enumerate(argv):
        if item == option and index + 1 < len(argv):
            values.append(argv[index + 1])
        elif item.startswith(option + "="):
            values.append(item.split("=", 1)[1])
    if values != [expected_selector]:
        blockers.append(f"role-bound runtime command must pass exactly one {option} matching model evidence")


def _runtime_profile_runner_check(profile_runner: str, enabled: bool) -> dict[str, Any]:
    record: dict[str, Any] = {
        "checked": enabled,
        "available": None,
        "argv_count": None,
        "runner_name": None,
        "resolution": "not_checked",
        "runner_path": "not_committed",
        "raw_runner": "not_committed",
    }
    if not enabled:
        return record
    try:
        runner_argv = shlex.split(profile_runner)
    except ValueError as exc:
        record.update({"available": False, "argv_count": 0, "resolution": "parse_error", "error": str(exc)})
        return record
    record["argv_count"] = len(runner_argv)
    if not runner_argv:
        record.update({"available": False, "resolution": "empty"})
        return record
    runner = runner_argv[0]
    record["runner_name"] = Path(runner).name or "runner"
    runner_path = Path(runner)
    if runner_path.is_absolute() or "/" in runner or "\\" in runner:
        record["available"] = runner_path.is_file() and os.access(runner_path, os.X_OK)
        record["resolution"] = "explicit_path_executable" if record["available"] else "explicit_path_unavailable"
        return record
    record["available"] = shutil.which(runner) is not None
    record["resolution"] = "path_lookup_found" if record["available"] else "path_lookup_missing"
    return record


def _session_state_from_action(action: str, blockers: list[str]) -> str:
    if action == "list":
        return ""
    state = MANEGE_SESSION_ACTION_STATES.get(action)
    if not state:
        blockers.append("--session-action must be supported")
        return ""
    return state


def _session_lifecycle_from_evidence(
    evidence: dict[str, Any],
    label: str,
    blockers: list[str],
    *,
    raw_evidence: str = "",
) -> dict[str, Any] | None:
    if evidence.get("kind") != "manege_private_session_ref_evidence":
        blockers.append(f"{label} kind must be manege_private_session_ref_evidence")
        return None
    if _text(evidence.get("status")) != "session_ref_recorded":
        blockers.append(f"{label} status must be session_ref_recorded")

    session_id = _text(evidence.get("session_id"))
    if not _safe_id(session_id):
        blockers.append(f"{label} needs safe session_id")
    state = _text(evidence.get("state"))
    if state not in MANEGE_SESSION_STATES:
        blockers.append(f"{label} state must be supported")
    expected_terminal = state in MANEGE_SESSION_TERMINAL_STATES

    session_value = evidence.get("session")
    if not isinstance(session_value, dict):
        blockers.append(f"{label} needs session mapping")
        session_value = {}
    session_ref = _private_ref(session_value.get("ref"), f"{label} session.ref", blockers, required=True)
    session_state = _text(session_value.get("state"))
    if session_state and state and session_state != state:
        blockers.append(f"{label} session.state must match state")
    terminal = bool(session_value.get("terminal"))
    if terminal != expected_terminal:
        blockers.append(f"{label} session.terminal must match state")
    reason_code = _text(evidence.get("reason_code"))
    if state in MANEGE_SESSION_REASON_REQUIRED_STATES and not reason_code:
        blockers.append(f"{label} reason_code is required for {state} session state")
    if reason_code and not _safe_id(reason_code):
        blockers.append(f"{label} reason_code must be a safe identifier")

    backend_value = evidence.get("backend")
    backend: dict[str, Any] = {}
    if isinstance(backend_value, dict):
        backend = backend_value
        backend_key = _text(backend.get("key"))
        if backend_key not in MANEGE_RUNTIME_BACKENDS:
            blockers.append(f"{label} backend.key must be supported")
        if _text(backend.get("runtime_policy")) != "operator_local_private_session":
            blockers.append(f"{label} backend.runtime_policy must be operator_local_private_session")
    else:
        blockers.append(f"{label} needs backend mapping")

    launch_head_sha = _text(evidence.get("launch_head_sha")).lower()
    if launch_head_sha and not SHA_RE.fullmatch(launch_head_sha):
        blockers.append(f"{label} launch_head_sha must be a 40-character SHA")

    command_profile_value = evidence.get("command_profile")
    command_profile: dict[str, Any] = {}
    if isinstance(command_profile_value, dict):
        command_profile = command_profile_value
        profile_key = _text(command_profile.get("key"))
        if profile_key not in MANEGE_RUNTIME_COMMAND_PROFILES:
            blockers.append(f"{label} command_profile.key must be supported")
        if command_profile.get("generated_argv_committed") is not False:
            blockers.append(f"{label} command_profile.generated_argv_committed must be false")
        if command_profile.get("runner_path_committed") is not False:
            blockers.append(f"{label} command_profile.runner_path_committed must be false")
    else:
        blockers.append(f"{label} needs command_profile mapping")

    private_boundary = evidence.get("private_boundary")
    if not isinstance(private_boundary, dict):
        blockers.append(f"{label} needs private_boundary mapping")
    else:
        if _text(private_boundary.get("session_ref")) != "private_ref_only":
            blockers.append(f"{label} private_boundary.session_ref must be private_ref_only")
        for key in (
            "raw_prompts",
            "raw_transcripts",
            "host_paths",
            "provider_payloads",
            "model_routes",
            "raw_runtime_output",
        ):
            if _text(private_boundary.get(key)) != "not_committed":
                blockers.append(f"{label} private_boundary.{key} must be not_committed")

    safety = evidence.get("safety_boundary")
    if not isinstance(safety, dict):
        blockers.append(f"{label} needs safety_boundary mapping")
    else:
        if safety.get("session_ref_evidence_written") is not True:
            blockers.append(f"{label} safety_boundary.session_ref_evidence_written must be true")
        for key in (
            "speculoos_host_session_spawned",
            "speculoos_provider_call_performed",
            "branch_pushed",
            "pull_request_opened",
            "merge_performed",
            "release_performed",
        ):
            if bool(safety.get(key)):
                blockers.append(f"{label} safety_boundary.{key} must be false")

    session_timeout = _positive_int(session_value.get("timeout_seconds"))
    return {
        "source_session_ref_evidence": raw_evidence or None,
        "session_id": session_id or None,
        "ref": session_ref or None,
        "state": state or None,
        "terminal": expected_terminal,
        "attachable": bool(session_value.get("attachable")),
        "cancel_requested": bool(session_value.get("cancel_requested")),
        "timeout_seconds": session_timeout,
        "reason_code": reason_code or None,
        "launch_evidence": _text(evidence.get("launch_evidence")) or None,
        "launch_id": _text(evidence.get("launch_id")) or None,
        "launch_head_sha": launch_head_sha or None,
        "lane": evidence.get("lane") if isinstance(evidence.get("lane"), dict) else {},
        "backend": backend,
        "command_profile": command_profile,
        "created_at": _text(evidence.get("created_at")) or None,
    }


def _launch_summary_from_evidence(
    evidence: dict[str, Any],
    label: str,
    blockers: list[str],
    *,
    raw_launch: str = "",
) -> dict[str, Any] | None:
    if evidence.get("kind") != "manege_compagnon_launch_evidence":
        blockers.append(f"{label} kind must be manege_compagnon_launch_evidence")
        return None
    status = _text(evidence.get("status"))
    if status != "launch_ready":
        blockers.append(f"{label} status must be launch_ready")

    launch_id = _text(evidence.get("launch_id"))
    if not _safe_id(launch_id):
        blockers.append(f"{label} needs safe launch_id")
    handoff_id = _text(evidence.get("handoff_id"))
    if handoff_id and not _safe_id(handoff_id):
        blockers.append(f"{label} handoff_id must be safe")

    lane = _lane_from_run_evidence(evidence, label, blockers)
    task = _text(evidence.get("task"))
    manifest = _text(evidence.get("manifest"))
    if not manifest:
        blockers.append(f"{label} needs manifest path")

    head_sha = _text(evidence.get("head_sha")).lower()
    if not SHA_RE.fullmatch(head_sha):
        blockers.append(f"{label} head_sha must be a 40-character SHA")
    current_head_sha = _text(evidence.get("current_head_sha")).lower()
    if current_head_sha and not SHA_RE.fullmatch(current_head_sha):
        blockers.append(f"{label} current_head_sha must be a 40-character SHA")

    request_value = evidence.get("request")
    request: dict[str, Any] = {}
    if isinstance(request_value, dict):
        request = request_value
    else:
        blockers.append(f"{label} needs request mapping")

    executor_profile_value = evidence.get("executor_profile")
    executor_profile: dict[str, Any] = {}
    if isinstance(executor_profile_value, dict):
        executor_profile = executor_profile_value
    else:
        blockers.append(f"{label} needs executor_profile mapping")

    launch_policy_value = evidence.get("launch_policy")
    launch_policy: dict[str, Any] = {}
    if isinstance(launch_policy_value, dict):
        launch_policy = launch_policy_value
        runtime_backend = _text(launch_policy.get("runtime_backend"))
        if runtime_backend not in MANEGE_RUNTIME_BACKENDS:
            blockers.append(f"{label} launch_policy.runtime_backend must be supported")
        if launch_policy.get("launch_authorized") is not True:
            blockers.append(f"{label} launch_policy.launch_authorized must be true")
        if _text(launch_policy.get("external_worker_output_expected")) != "private_ref_only":
            blockers.append(f"{label} launch_policy.external_worker_output_expected must be private_ref_only")
    else:
        blockers.append(f"{label} needs launch_policy mapping")
        runtime_backend = ""

    private_boundary = evidence.get("private_boundary")
    if not isinstance(private_boundary, dict):
        blockers.append(f"{label} needs private_boundary mapping")
    else:
        if private_boundary.get("committed_command_material") is not False:
            blockers.append(f"{label} private_boundary.committed_command_material must be false")
        if _text(private_boundary.get("transcript")) != "private_ref_only":
            blockers.append(f"{label} private_boundary.transcript must be private_ref_only")

    safety = evidence.get("safety_boundary")
    if not isinstance(safety, dict):
        blockers.append(f"{label} needs safety_boundary mapping")
    else:
        if safety.get("launch_evidence_written") is not True:
            blockers.append(f"{label} safety_boundary.launch_evidence_written must be true")
        for key in (
            "executor_spawned",
            "host_session_spawned",
            "shell_command_executed",
            "branch_pushed",
            "pull_request_opened",
            "merge_performed",
            "release_performed",
            "provider_call_performed",
        ):
            if bool(safety.get(key)):
                blockers.append(f"{label} safety_boundary.{key} must be false")

    return {
        "source_launch_evidence": raw_launch or None,
        "launch_id": launch_id or None,
        "handoff_id": handoff_id or None,
        "status": status or None,
        "task": task or None,
        "lane": lane,
        "manifest": manifest or None,
        "head_sha": head_sha or None,
        "current_head_sha": current_head_sha or None,
        "backend": {
            "key": runtime_backend or None,
            "source": "launch_policy",
            "runtime_policy": "external_private_runtime",
        },
        "request": request,
        "executor_profile": executor_profile,
        "created_at": _text(evidence.get("created_at")) or None,
    }


def _worker_output_summary_from_evidence(
    evidence: dict[str, Any],
    label: str,
    blockers: list[str],
    *,
    raw_worker: str = "",
) -> dict[str, Any] | None:
    if evidence.get("kind") != "manege_runtime_worker_output_evidence":
        blockers.append(f"{label} kind must be manege_runtime_worker_output_evidence")
        return None
    status = _text(evidence.get("status"))
    if status not in ("worker_output_ready", "worker_output_reported"):
        blockers.append(f"{label} status must be worker_output_ready or worker_output_reported")
    result = _text(evidence.get("result"))
    if result not in MANEGE_WORKER_RESULTS:
        blockers.append(f"{label} result must be supported")

    worker_id = _text(evidence.get("worker_id"))
    if not _safe_id(worker_id):
        blockers.append(f"{label} needs safe worker_id")
    launch_id = _text(evidence.get("launch_id"))
    if launch_id and not _safe_id(launch_id):
        blockers.append(f"{label} launch_id must be safe")
    handoff_id = _text(evidence.get("handoff_id"))
    if handoff_id and not _safe_id(handoff_id):
        blockers.append(f"{label} handoff_id must be safe")

    lane = _lane_from_run_evidence(evidence, label, blockers)
    task = _text(evidence.get("task"))
    manifest = _text(evidence.get("manifest"))
    if not manifest:
        blockers.append(f"{label} needs manifest path")
    raw_launch = _text(evidence.get("launch_evidence"))
    if not raw_launch:
        blockers.append(f"{label} needs launch_evidence path")

    launch_head_sha = _text(evidence.get("launch_head_sha")).lower()
    if not SHA_RE.fullmatch(launch_head_sha):
        blockers.append(f"{label} launch_head_sha must be a 40-character SHA")
    current_head_sha = _text(evidence.get("current_head_sha")).lower()
    if current_head_sha and not SHA_RE.fullmatch(current_head_sha):
        blockers.append(f"{label} current_head_sha must be a 40-character SHA")

    backend_value = evidence.get("backend")
    backend: dict[str, Any] = {}
    if isinstance(backend_value, dict):
        backend = backend_value
        backend_key = _text(backend.get("key"))
        if backend_key not in MANEGE_RUNTIME_BACKENDS:
            blockers.append(f"{label} backend.key must be supported")
        if _text(backend.get("runtime_policy")) != "external_private_runtime":
            blockers.append(f"{label} backend.runtime_policy must be external_private_runtime")
    else:
        blockers.append(f"{label} needs backend mapping")

    private_output_value = evidence.get("private_output")
    private_output: dict[str, Any] = {}
    if isinstance(private_output_value, dict):
        private_output = private_output_value
        private_ref = _private_ref(private_output.get("ref"), f"{label} private_output.ref", blockers, required=True)
        output_sha256 = _optional_sha256(private_output.get("sha256"), f"{label} private_output.sha256", blockers)
        if _text(private_output.get("role")) != "evidence":
            blockers.append(f"{label} private_output.role must be evidence")
    else:
        blockers.append(f"{label} needs private_output mapping")
        private_ref = ""
        output_sha256 = ""

    authority = evidence.get("worker_authority")
    if not isinstance(authority, dict):
        blockers.append(f"{label} needs worker_authority mapping")
    else:
        if _text(authority.get("worker_output_role")) != "evidence":
            blockers.append(f"{label} worker_authority.worker_output_role must be evidence")
        if _text(authority.get("merge_authority")) != "none":
            blockers.append(f"{label} worker_authority.merge_authority must be none")
        if _text(authority.get("publish_authority")) != "none":
            blockers.append(f"{label} worker_authority.publish_authority must be none")
        if authority.get("review_required_before_integration") is not True:
            blockers.append(f"{label} worker_authority.review_required_before_integration must be true")

    private_boundary = evidence.get("private_boundary")
    if not isinstance(private_boundary, dict):
        blockers.append(f"{label} needs private_boundary mapping")
    else:
        if private_boundary.get("committed_command_material") is not False:
            blockers.append(f"{label} private_boundary.committed_command_material must be false")
        if _text(private_boundary.get("transcript")) != "private_ref_only":
            blockers.append(f"{label} private_boundary.transcript must be private_ref_only")
        if _text(private_boundary.get("raw_worker_output")) != "not_committed":
            blockers.append(f"{label} private_boundary.raw_worker_output must be not_committed")

    safety = evidence.get("safety_boundary")
    if not isinstance(safety, dict):
        blockers.append(f"{label} needs safety_boundary mapping")
    else:
        if safety.get("worker_output_evidence_written") is not True:
            blockers.append(f"{label} safety_boundary.worker_output_evidence_written must be true")
        for key in (
            "speculoos_executor_spawned",
            "speculoos_host_session_spawned",
            "speculoos_shell_command_executed",
            "speculoos_provider_call_performed",
            "branch_pushed",
            "pull_request_opened",
            "merge_performed",
            "release_performed",
        ):
            if bool(safety.get(key)):
                blockers.append(f"{label} safety_boundary.{key} must be false")

    return {
        "source_worker_output_evidence": raw_worker or None,
        "worker_id": worker_id or None,
        "status": status or None,
        "result": result or None,
        "task": task or None,
        "lane": lane,
        "manifest": manifest or None,
        "launch_evidence": raw_launch or None,
        "launch_id": launch_id or None,
        "handoff_id": handoff_id or None,
        "launch_head_sha": launch_head_sha or None,
        "current_head_sha": current_head_sha or None,
        "backend": backend,
        "private_output": {
            "ref": private_ref or None,
            "sha256": output_sha256 or None,
            "summary": _text(private_output.get("summary")) or None,
            "role": "evidence",
        },
        "created_at": _text(evidence.get("created_at")) or None,
    }


def _admitted_worker_run_summary_from_evidence(
    evidence: dict[str, Any],
    label: str,
    blockers: list[str],
    *,
    raw_run: str = "",
) -> dict[str, Any] | None:
    if evidence.get("kind") != "manege_lane_run_evidence":
        blockers.append(f"{label} kind must be manege_lane_run_evidence")
        return None
    status = _text(evidence.get("status"))
    if status != "completed":
        blockers.append(f"{label} status must be completed")

    run_id = _text(evidence.get("run_id"))
    if run_id and not _safe_id(run_id):
        blockers.append(f"{label} run_id must be safe")
    lane = _lane_from_run_evidence(evidence, label, blockers)
    task = _text(evidence.get("task")) or _text(lane.get("task"))
    manifest = _text(evidence.get("manifest"))
    if not manifest:
        blockers.append(f"{label} needs manifest path")
    head_sha = _text(evidence.get("head_sha")).lower()
    if head_sha and not SHA_RE.fullmatch(head_sha):
        blockers.append(f"{label} head_sha must be a 40-character SHA")

    worker_admission_value = evidence.get("worker_admission")
    if not isinstance(worker_admission_value, dict):
        blockers.append(f"{label} needs worker_admission mapping")
        worker_admission_value = {}
    source_worker = _text(worker_admission_value.get("source_worker_output_evidence"))
    if not source_worker:
        blockers.append(f"{label} worker_admission.source_worker_output_evidence is required")
    source_launch = _text(worker_admission_value.get("source_launch_evidence"))
    if not source_launch:
        blockers.append(f"{label} worker_admission.source_launch_evidence is required")

    private_output_value = worker_admission_value.get("private_output")
    private_output: dict[str, Any] = {}
    if isinstance(private_output_value, dict):
        private_output = private_output_value
        _private_ref(private_output.get("ref"), f"{label} worker_admission.private_output.ref", blockers, required=True)
        _optional_sha256(private_output.get("sha256"), f"{label} worker_admission.private_output.sha256", blockers)
    else:
        blockers.append(f"{label} needs worker_admission.private_output mapping")

    session_lifecycle_value = worker_admission_value.get("session_lifecycle")
    session_lifecycle = None
    if isinstance(session_lifecycle_value, dict):
        session_state = _text(session_lifecycle_value.get("state"))
        if session_state and session_state != "completed":
            blockers.append(f"{label} worker_admission.session_lifecycle.state must be completed")
        _private_ref(
            session_lifecycle_value.get("ref"),
            f"{label} worker_admission.session_lifecycle.ref",
            blockers,
            required=True,
        )
        session_lifecycle = session_lifecycle_value
    elif session_lifecycle_value is not None:
        blockers.append(f"{label} worker_admission.session_lifecycle must be a mapping when present")

    safety = evidence.get("safety_boundary")
    if not isinstance(safety, dict):
        blockers.append(f"{label} needs safety_boundary mapping")
    else:
        if safety.get("worker_output_admitted") is not True:
            blockers.append(f"{label} safety_boundary.worker_output_admitted must be true")
        for key in (
            "executor_spawned",
            "host_session_spawned",
            "shell_command_executed",
            "provider_call_performed",
            "branch_pushed",
            "pull_request_opened",
            "merge_performed",
            "release_performed",
        ):
            if bool(safety.get(key)):
                blockers.append(f"{label} safety_boundary.{key} must be false")

    return {
        "source_run_evidence": raw_run or None,
        "run_id": run_id or None,
        "status": status or None,
        "task": task or None,
        "lane": lane,
        "manifest": manifest or None,
        "head_sha": head_sha or None,
        "worker_admission": {
            "source_worker_output_evidence": source_worker or None,
            "source_launch_evidence": source_launch or None,
            "worker_id": _text(worker_admission_value.get("worker_id")) or None,
            "worker_status": _text(worker_admission_value.get("worker_status")) or None,
            "worker_result": _text(worker_admission_value.get("worker_result")) or None,
            "private_output": private_output,
            "session_lifecycle": session_lifecycle,
        },
        "created_at": _text(evidence.get("created_at")) or None,
    }


def _worker_registry_from_evidence(
    evidence: dict[str, Any],
    label: str,
    blockers: list[str],
    *,
    raw_evidence: str = "",
) -> dict[str, Any] | None:
    if evidence.get("kind") != "manege_worker_registry_evidence":
        blockers.append(f"{label} kind must be manege_worker_registry_evidence")
        return None
    status = _text(evidence.get("status"))
    if status != "registry_ready":
        blockers.append(f"{label} status must be registry_ready")

    registry_id = _text(evidence.get("registry_id"))
    if not _safe_id(registry_id):
        blockers.append(f"{label} needs safe registry_id")
    task = _text(evidence.get("task"))
    manifest = _text(evidence.get("manifest"))
    if not manifest:
        blockers.append(f"{label} needs manifest path")
    head_sha = _text(evidence.get("head_sha")).lower()
    if head_sha and not SHA_RE.fullmatch(head_sha):
        blockers.append(f"{label} head_sha must be a 40-character SHA")

    lane_value = evidence.get("lane")
    lane: dict[str, Any] = {}
    if isinstance(lane_value, dict):
        lane = lane_value
        if not _safe_id(_text(lane.get("id"))):
            blockers.append(f"{label} lane.id must be safe")
        branch = _text(lane.get("branch"))
        if branch and not _safe_branch(branch):
            blockers.append(f"{label} lane.branch must be safe")
    else:
        blockers.append(f"{label} needs lane mapping")

    attempts_value = evidence.get("attempts")
    attempts: list[dict[str, Any]] = []
    if isinstance(attempts_value, list):
        for index, attempt in enumerate(attempts_value, start=1):
            if not isinstance(attempt, dict):
                blockers.append(f"{label} attempts[{index}] must be a mapping")
                continue
            attempts.append(
                {
                    "label": _text(attempt.get("label")) or None,
                    "launch_id": _text(attempt.get("launch_id")) or None,
                    "handoff_id": _text(attempt.get("handoff_id")) or None,
                    "session_id": _text(attempt.get("session_id")) or None,
                    "worker_id": _text(attempt.get("worker_id")) or None,
                    "run_id": _text(attempt.get("run_id")) or None,
                    "state": _text(attempt.get("state")) or None,
                    "reason_code": _text(attempt.get("reason_code")) or None,
                }
            )
    else:
        blockers.append(f"{label} needs attempts list")

    flow_value = evidence.get("flow")
    if not isinstance(flow_value, dict):
        blockers.append(f"{label} needs flow mapping")
        return None
    flow_state = _text(flow_value.get("state"))
    if flow_state not in MANEGE_WORKER_REGISTRY_FLOW_STATES:
        blockers.append(f"{label} flow.state must be supported")
    handoff_gate_allowed = bool(flow_value.get("handoff_gate_allowed"))
    if handoff_gate_allowed != (flow_state == "handoff_required"):
        blockers.append(f"{label} flow.handoff_gate_allowed must match flow.state")

    private_boundary = evidence.get("private_boundary")
    if not isinstance(private_boundary, dict):
        blockers.append(f"{label} needs private_boundary mapping")
    else:
        if _text(private_boundary.get("session_refs")) != "private_ref_only":
            blockers.append(f"{label} private_boundary.session_refs must be private_ref_only")
        for key in ("raw_prompts", "raw_transcripts", "host_paths", "provider_payloads", "model_routes", "raw_runtime_output"):
            if _text(private_boundary.get(key)) != "not_committed":
                blockers.append(f"{label} private_boundary.{key} must be not_committed")

    safety = evidence.get("safety_boundary")
    if not isinstance(safety, dict):
        blockers.append(f"{label} needs safety_boundary mapping")
    else:
        if safety.get("registry_evidence_written") is not True:
            blockers.append(f"{label} safety_boundary.registry_evidence_written must be true")
        for key in (
            "speculoos_executor_spawned",
            "speculoos_host_session_spawned",
            "speculoos_shell_command_executed",
            "speculoos_provider_call_performed",
            "branch_pushed",
            "pull_request_opened",
            "merge_performed",
            "release_performed",
        ):
            if bool(safety.get(key)):
                blockers.append(f"{label} safety_boundary.{key} must be false")

    return {
        "source_worker_registry_evidence": raw_evidence or None,
        "registry_id": registry_id or None,
        "status": status or None,
        "task": task or None,
        "lane": lane,
        "manifest": manifest or None,
        "head_sha": head_sha or None,
        "attempts": attempts,
        "flow": {
            "state": flow_state or None,
            "next_action": _text(flow_value.get("next_action")) or None,
            "attempt_count": _positive_int(flow_value.get("attempt_count")) or 0,
            "active_attempt_labels": _list(flow_value.get("active_attempt_labels")),
            "terminal_attempt_labels": _list(flow_value.get("terminal_attempt_labels")),
            "admission_ready_attempt_labels": _list(flow_value.get("admission_ready_attempt_labels")),
            "completed_run_labels": _list(flow_value.get("completed_run_labels")),
            "latest_attempt_label": _text(flow_value.get("latest_attempt_label")) or None,
            "latest_terminal_attempt_label": _text(flow_value.get("latest_terminal_attempt_label")) or None,
            "latest_terminal_reason_code": _text(flow_value.get("latest_terminal_reason_code")) or None,
            "handoff_gate_allowed": handoff_gate_allowed,
        },
        "created_at": _text(evidence.get("created_at")) or None,
    }


def _manege_session_ref(args: Namespace) -> int:
    report, facts, warnings, blockers, checks = _base_report(args, "manege session-ref")
    repo_root = Path(report["repo"])
    action = _text(getattr(args, "session_action", None)) or "create"
    if action not in MANEGE_SESSION_ACTIONS:
        blockers.append("--session-action must be supported")

    if action == "list":
        raw_evidence_paths = _list(getattr(args, "session_ref_evidence", []))
        if not raw_evidence_paths:
            blockers.append("manege session-ref --session-action list needs at least one --session-ref-evidence")
        _block_duplicates(raw_evidence_paths, "session ref evidence", blockers)
        sessions: list[dict[str, Any]] = []
        for index, raw_evidence in enumerate(raw_evidence_paths, start=1):
            evidence_path = _lane_session_ref_evidence_path(repo_root, raw_evidence, blockers) if raw_evidence else None
            evidence = _load_json_mapping(evidence_path, f"session ref evidence[{index}]", blockers) if evidence_path else None
            if evidence:
                lifecycle = _session_lifecycle_from_evidence(
                    evidence,
                    f"session ref evidence[{index}]",
                    blockers,
                    raw_evidence=raw_evidence,
                )
                if lifecycle:
                    sessions.append(lifecycle)

        checks.append(_check("manege_session_ref_list_count", "passed" if sessions else "blocked", str(len(sessions))))
        checks.append(_check("manege_session_ref_write_gate", "passed", "read-only list"))
        facts["manege_session_ref_list_count"] = str(len(sessions))
        report.update(
            {
                "status": "blocked" if blockers else "ok",
                "session_action": action,
                "session_ref_evidence": raw_evidence_paths,
                "sessions": sessions,
                "write_boundary": {
                    "writes": False,
                    "session_ref_evidence_written": False,
                    "host_session_spawned": False,
                    "provider_call_performed": False,
                    "branch_pushed": False,
                    "pull_request_opened": False,
                    "merge_performed": False,
                    "release_performed": False,
                    "external_calls": False,
                },
            }
        )
        emit_report(report, bool(getattr(args, "json", False)))
        return 1 if blockers else 0

    state = _session_state_from_action(action, blockers)
    raw_launch = _text(getattr(args, "launch_evidence", None))
    if not raw_launch:
        blockers.append("manege session-ref needs --launch-evidence")
    launch_path = _lane_launch_evidence_path(repo_root, raw_launch, blockers) if raw_launch else None
    launch = _load_json_mapping(launch_path, "launch evidence", blockers) if launch_path else None

    session_id = _text(getattr(args, "session_id", None)) or "lane-session"
    if not _safe_id(session_id):
        blockers.append("manege session-ref needs safe --session-id")
    session_ref = _private_ref(getattr(args, "session_ref", None), "--session-ref", blockers, required=True)
    requested_backend = _text(getattr(args, "backend", None))
    command_profile = _text(getattr(args, "command_profile", None))
    if not command_profile:
        blockers.append("manege session-ref needs --command-profile")
    elif command_profile not in MANEGE_RUNTIME_COMMAND_PROFILES:
        blockers.append("--command-profile must be supported")
    reason_code = _bounded_text(getattr(args, "reason_code", None), "--reason-code", blockers, max_length=120)
    if reason_code and not _safe_id(reason_code):
        blockers.append("--reason-code must be a safe identifier")
    if action in MANEGE_SESSION_REASON_REQUIRED_ACTIONS and not reason_code:
        blockers.append(f"manege session-ref --session-action {action} needs --reason-code")
    summary = _bounded_text(getattr(args, "summary", None), "--summary", blockers, max_length=240)
    timeout_seconds = _positive_int(getattr(args, "timeout_seconds", None)) or 120
    expected_launch_head_sha = _text(getattr(args, "expected_launch_head_sha", None))
    if expected_launch_head_sha and not SHA_RE.fullmatch(expected_launch_head_sha):
        blockers.append("--expected-launch-head-sha must be a 40-character SHA")

    raw_previous = _text(getattr(args, "previous_session_ref_evidence", None))
    previous_lifecycle: dict[str, Any] | None = None
    if raw_previous:
        previous_path = _lane_session_ref_evidence_path(
            repo_root,
            raw_previous,
            blockers,
            label="--previous-session-ref-evidence",
        )
        previous = _load_json_mapping(previous_path, "previous session ref evidence", blockers) if previous_path else None
        if previous:
            previous_lifecycle = _session_lifecycle_from_evidence(
                previous,
                "previous session ref evidence",
                blockers,
                raw_evidence=raw_previous,
            )

    confirm_session_ref = bool(getattr(args, "confirm_session_ref", False))
    dry_run = bool(getattr(args, "dry_run", False)) or not confirm_session_ref
    if confirm_session_ref and getattr(args, "dry_run", False):
        warnings.append("--dry-run was supplied with --confirm-session-ref; no session reference evidence will be written")

    lane: dict[str, str] = {"id": "unknown", "task": "", "branch": ""}
    launch_id = ""
    launch_head_sha = ""
    raw_manifest = ""
    request: dict[str, Any] = {}
    executor_profile: dict[str, Any] = {}
    launch_policy: dict[str, Any] = {}
    runtime_backend = ""

    if launch:
        if launch.get("kind") != "manege_compagnon_launch_evidence":
            blockers.append("launch evidence kind must be manege_compagnon_launch_evidence")
        if _text(launch.get("status")) != "launch_ready":
            blockers.append("launch evidence status must be launch_ready before session reference evidence")
        launch_id = _text(launch.get("launch_id"))
        if not _safe_id(launch_id):
            blockers.append("launch evidence needs safe launch_id")
        launch_task = _text(launch.get("task"))
        if report["task"] and launch_task and report["task"] != launch_task:
            blockers.append("launch evidence task must match --task")
        elif not report["task"] and launch_task:
            report["task"] = launch_task
        lane = _lane_from_run_evidence(launch, "launch evidence", blockers)
        launch_head_sha = _text(launch.get("head_sha"))
        if not SHA_RE.fullmatch(launch_head_sha):
            blockers.append("launch evidence head_sha must be a 40-character SHA")
        if expected_launch_head_sha and launch_head_sha and expected_launch_head_sha != launch_head_sha:
            blockers.append("launch evidence head_sha must match --expected-launch-head-sha")

        request_value = launch.get("request")
        if isinstance(request_value, dict):
            request = request_value
        else:
            blockers.append("launch evidence needs request mapping")
        executor_profile_value = launch.get("executor_profile")
        if isinstance(executor_profile_value, dict):
            executor_profile = executor_profile_value
        else:
            blockers.append("launch evidence needs executor_profile mapping")
        launch_policy_value = launch.get("launch_policy")
        if isinstance(launch_policy_value, dict):
            launch_policy = launch_policy_value
            runtime_backend = _text(launch_policy.get("runtime_backend"))
            if runtime_backend not in MANEGE_RUNTIME_BACKENDS:
                blockers.append("launch evidence runtime_backend must be supported")
            if launch_policy.get("launch_authorized") is not True:
                blockers.append("launch evidence must have launch_policy.launch_authorized true")
            if _text(launch_policy.get("external_worker_output_expected")) != "private_ref_only":
                blockers.append("launch evidence must expect private-ref worker output")
        else:
            blockers.append("launch evidence needs launch_policy mapping")
        if requested_backend and runtime_backend and requested_backend != runtime_backend:
            blockers.append("--backend must match launch evidence runtime_backend")
        elif requested_backend and requested_backend not in MANEGE_RUNTIME_BACKENDS:
            blockers.append("--backend must be supported")

        raw_manifest = _text(launch.get("manifest"))
        if not raw_manifest:
            blockers.append("launch evidence needs manifest path")

    backend_key = requested_backend or runtime_backend
    runtime_adapter_contract: dict[str, Any] | None = None
    if backend_key:
        contract_blocker_count = len(blockers)
        runtime_adapter_contract = _runtime_adapter_contract(backend_key, executor_profile, blockers)
        checks.append(
            _check(
                "manege_session_ref_backend_contract",
                "blocked" if len(blockers) > contract_blocker_count else "passed",
                backend_key,
            )
        )
    else:
        blockers.append("manege session-ref needs --backend or launch runtime_backend")

    profile_blocker_count = len(blockers)
    command_profile_contract = _runtime_command_profile_contract(command_profile, backend_key, executor_profile, blockers)
    checks.append(
        _check(
            "manege_session_ref_command_profile",
            "blocked" if len(blockers) > profile_blocker_count else "passed" if command_profile_contract else "blocked",
            command_profile or "missing",
        )
    )

    if previous_lifecycle:
        if previous_lifecycle["session_id"] != session_id:
            blockers.append("previous session ref evidence session_id must match --session-id")
        if previous_lifecycle["ref"] != session_ref:
            blockers.append("previous session ref evidence session ref must match --session-ref")
        if previous_lifecycle["launch_evidence"] and raw_launch and previous_lifecycle["launch_evidence"] != raw_launch:
            blockers.append("previous session ref evidence launch_evidence must match --launch-evidence")
        if previous_lifecycle["launch_head_sha"] and launch_head_sha and previous_lifecycle["launch_head_sha"] != launch_head_sha.lower():
            blockers.append("previous session ref evidence launch_head_sha must match launch evidence head_sha")
        previous_lane = previous_lifecycle["lane"] if isinstance(previous_lifecycle.get("lane"), dict) else {}
        if previous_lane and lane and previous_lane.get("id") != lane.get("id"):
            blockers.append("previous session ref evidence lane must match launch evidence lane")
        previous_backend = previous_lifecycle["backend"] if isinstance(previous_lifecycle.get("backend"), dict) else {}
        if _text(previous_backend.get("key")) and backend_key and _text(previous_backend.get("key")) != backend_key:
            blockers.append("previous session ref evidence backend must match launch evidence backend")
        previous_command_profile = previous_lifecycle["command_profile"] if isinstance(previous_lifecycle.get("command_profile"), dict) else {}
        if _text(previous_command_profile.get("key")) and command_profile and _text(previous_command_profile.get("key")) != command_profile:
            blockers.append("previous session ref evidence command_profile must match --command-profile")
        if previous_lifecycle["terminal"]:
            blockers.append("previous session ref evidence is already terminal")
        allowed_previous_states = MANEGE_SESSION_PREVIOUS_STATES.get(action, ())
        previous_state = _text(previous_lifecycle.get("state"))
        if action == "create":
            blockers.append("session action create cannot use --previous-session-ref-evidence")
        elif previous_state and previous_state not in allowed_previous_states:
            blockers.append(f"session action {action} cannot follow previous session state {previous_state}")

    session_path = launch_path.with_name(f"session-{session_id}.json") if launch_path else None
    session_display = _lane_session_ref_evidence_display(raw_launch, session_id) if raw_launch else None
    terminal = state in MANEGE_SESSION_TERMINAL_STATES
    session_record = {
        "schema_version": "0.1",
        "kind": "manege_private_session_ref_evidence",
        "session_id": session_id,
        "status": "planned" if dry_run else "session_ref_recorded",
        "action": action,
        "state": state,
        "task": report["task"],
        "launch_evidence": raw_launch or None,
        "launch_id": launch_id or None,
        "lane": lane,
        "manifest": raw_manifest or None,
        "launch_head_sha": launch_head_sha or None,
        "previous_session_ref_evidence": raw_previous or None,
        "previous_state": previous_lifecycle["state"] if previous_lifecycle else None,
        "backend": {
            "key": backend_key or None,
            "source": "session_lifecycle_contract",
            "runtime_policy": "operator_local_private_session",
        },
        "runtime_adapter": runtime_adapter_contract,
        "command_profile": {
            "key": command_profile_contract["key"] if command_profile_contract else command_profile or None,
            "backend": command_profile_contract["backend"] if command_profile_contract else backend_key or None,
            "launcher_contract": command_profile_contract["launcher_contract"] if command_profile_contract else None,
            "supported_compagnons": command_profile_contract["supported_compagnons"] if command_profile_contract else [],
            "session_ref_role": "private_runtime_session_ref",
            "generated_argv_committed": False,
            "runner_path_committed": False,
        },
        "session": {
            "ref": session_ref or None,
            "state": state or None,
            "state_source": "operator_local_private_runner",
            "terminal": terminal,
            "attachable": not terminal,
            "cancel_requested": state == "cancelled",
            "timeout_seconds": timeout_seconds,
        },
        "request": {
            "allowed_paths": _list(request.get("allowed_paths")) if request else [],
        },
        "reason_code": reason_code or None,
        "summary": summary or None,
        "created_at": datetime.now(UTC).replace(microsecond=0).isoformat(),
        "private_boundary": {
            "session_ref": "private_ref_only",
            "raw_prompts": "not_committed",
            "raw_transcripts": "not_committed",
            "host_paths": "not_committed",
            "provider_payloads": "not_committed",
            "model_routes": "not_committed",
            "raw_runtime_output": "not_committed",
            "host_runtime_details": "operator_local_only",
        },
        "safety_boundary": {
            "session_ref_evidence_written": False,
            "speculoos_runtime_executed": False,
            "speculoos_host_session_spawned": False,
            "speculoos_provider_call_performed": False,
            "branch_pushed": False,
            "pull_request_opened": False,
            "merge_performed": False,
            "release_performed": False,
        },
        "next_evidence": {
            "worker_output_required": state == "completed",
            "admission_allowed_when_state": "completed",
            "terminal_state": terminal,
        },
    }
    if not blockers and not dry_run:
        assert session_path is not None
        session_record["safety_boundary"]["session_ref_evidence_written"] = True
        session_path.parent.mkdir(parents=True, exist_ok=True)
        session_path.write_text(json.dumps(session_record, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    checks.append(_check("manege_session_ref_write_gate", "passed" if confirm_session_ref else "info", "--confirm-session-ref" if confirm_session_ref else "dry-run by default"))
    checks.append(_check("manege_session_ref_private_ref", "passed" if session_ref.startswith("openclaw-private://") else "blocked", "private-ref-only"))
    checks.append(_check("manege_session_ref_no_speculoos_session_spawn", "passed", "session lifecycle evidence only"))
    facts["manege_session_ref_dry_run"] = "true" if dry_run else "false"
    facts["manege_session_ref_state"] = state or "missing"
    facts["manege_session_ref_backend"] = backend_key or "missing"

    report.update(
        {
            "status": "blocked" if blockers else "planned" if dry_run else "session_ref_recorded",
            "dry_run": dry_run,
            "session_action": action,
            "session_id": session_id,
            "state": state or None,
            "launch_evidence": raw_launch or None,
            "session_ref_evidence_file": session_display,
            "lane": lane,
            "backend": session_record["backend"],
            "command_profile": session_record["command_profile"],
            "session": session_record["session"],
            "previous_session": previous_lifecycle,
            "reason_code": reason_code or None,
            "next_evidence": session_record["next_evidence"],
            "write_boundary": {
                "session_ref_evidence_written": bool(not blockers and not dry_run),
                "host_session_spawned": False,
                "provider_call_performed": False,
                "runtime_executed": False,
                "branch_pushed": False,
                "pull_request_opened": False,
                "merge_performed": False,
                "release_performed": False,
                "external_calls": False,
            },
        }
    )
    emit_report(report, bool(getattr(args, "json", False)))
    return 1 if blockers else 0


def _collect_manege_worker_output(
    args: Namespace,
    *,
    command: str,
    confirm_attr: str,
    confirm_label: str,
    write_gate_check: str,
    no_spawn_check: str,
    runtime_adapter: bool = False,
) -> int:
    report, facts, warnings, blockers, checks = _base_report(args, command)
    repo_root = Path(report["repo"])
    raw_launch = _text(getattr(args, "launch_evidence", None))
    if not raw_launch:
        blockers.append(f"{command} needs --launch-evidence")
    launch_path = _lane_launch_evidence_path(repo_root, raw_launch, blockers) if raw_launch else None
    launch = _load_json_mapping(launch_path, "launch evidence", blockers) if launch_path else None
    expected_launch_head_sha = _text(getattr(args, "expected_launch_head_sha", None))
    if expected_launch_head_sha and not SHA_RE.fullmatch(expected_launch_head_sha):
        blockers.append("--expected-launch-head-sha must be a 40-character SHA")
    invocation_arg = _text(getattr(args, "runtime_invocation_evidence", None))
    invocation: dict[str, Any] | None = None
    invocation_path: Path | None = None
    runtime_correlation_claim_path: Path | None = None
    runtime_correlation_claim_display: str | None = None
    runtime_correlation_record: dict[str, Any] | None = None
    if role := _text(getattr(args, "role", None)):
        if not invocation_arg:
            blockers.append("role-bound worker output needs --runtime-invocation-evidence")
        else:
            invocation_path = _lane_runtime_invoke_evidence_path(repo_root, invocation_arg, blockers)
            if invocation_path is None:
                invocation = None
            else:
                invocation = _load_json_mapping(invocation_path, "runtime invocation evidence", blockers)
            token = os.environ.get("SPECULOOS_RUNTIME_CORRELATION_TOKEN", "")
            correlation = invocation.get("runtime_correlation") if isinstance(invocation, dict) else None
            expected_hash = correlation.get("sha256") if isinstance(correlation, dict) else None
            if not token or not isinstance(expected_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_hash):
                blockers.append("role-bound runtime correlation token is missing")
            elif hashlib.sha256(token.encode()).hexdigest() != expected_hash:
                blockers.append("role-bound runtime correlation token does not match invocation evidence")
            if isinstance(invocation, dict):
                invoke_id = _text(invocation.get("invoke_id"))
                if not invoke_id or Path(invocation_arg).name != f"invoke-{invoke_id}.json":
                    blockers.append("runtime invocation evidence path does not match invoke_id")
                elif invocation_path is not None:
                    runtime_correlation_claim_path = invocation_path.with_name(
                        f"correlation-{invoke_id}.json"
                    )
                    runtime_correlation_claim_display = str(
                        Path(invocation_arg).with_name(f"correlation-{invoke_id}.json")
                    )
                    if runtime_correlation_claim_path.exists():
                        blockers.append("runtime correlation token has already been consumed")
                if invocation.get("kind") != "manege_runtime_invocation_evidence" or invocation.get("status") != "runtime_invoked":
                    blockers.append("runtime invocation evidence kind/status is not a confirmed invocation")
                safety = invocation.get("safety_boundary") if isinstance(invocation.get("safety_boundary"), dict) else {}
                if safety.get("runtime_invocation_evidence_written") is not True or safety.get("session_start_confirmed") is not True:
                    blockers.append("runtime invocation evidence lacks confirmed safety/session start")
                if invocation.get("task") != report["task"] or invocation.get("launch_id") != (launch.get("launch_id") if isinstance(launch, dict) else None):
                    blockers.append("runtime invocation evidence is unrelated to launch/task")
                if invocation.get("launch_evidence") != raw_launch:
                    blockers.append("runtime invocation evidence launch reference does not match")
                if not isinstance(invocation.get("role_binding"), dict) or invocation["role_binding"].get("role") != role:
                    blockers.append("runtime invocation evidence role does not match worker role")
                session = invocation.get("session") if isinstance(invocation.get("session"), dict) else {}
                backend = invocation.get("backend") if isinstance(invocation.get("backend"), dict) else {}
                private_output = invocation.get("private_output") if isinstance(invocation.get("private_output"), dict) else {}
                if session.get("backend") != "tmux" or not session.get("id"):
                    blockers.append("runtime invocation evidence is not a confirmed tmux session")
                if session.get("status") != "started":
                    blockers.append("runtime invocation evidence session was not started")
                if (
                    session.get("cursor_init_attested") is not True
                    or safety.get("cursor_init_attested") is not True
                ):
                    blockers.append("runtime invocation evidence lacks confirmed Cursor init attestation")
                if session.get("id") != _text(getattr(args, "session_id", None)) and getattr(args, "session_id", None):
                    blockers.append("runtime invocation evidence session id does not match requested session")
                if backend.get("key") != "cursor-composer":
                    blockers.append("runtime invocation evidence backend does not match role-bound Cursor runtime")
                if not private_output.get("ref"):
                    blockers.append("runtime invocation evidence lacks private output binding")
                if private_output.get("ref") != _text(getattr(args, "private_output_ref", None)):
                    blockers.append("runtime invocation evidence private output ref does not match")
                launch_head_sha = launch.get("head_sha") if isinstance(launch, dict) else None
                if invocation.get("launch_head_sha") != launch_head_sha:
                    blockers.append("runtime invocation evidence head does not match launch")
                if invocation.get("lane") != (launch.get("lane") if isinstance(launch, dict) else None):
                    blockers.append("runtime invocation evidence lane does not match launch")
                if invocation.get("manifest") != (launch.get("manifest") if isinstance(launch, dict) else None):
                    blockers.append("runtime invocation evidence manifest does not match launch")
                runtime_correlation_record = {
                    "invocation_evidence": invocation_arg,
                    "consumption_evidence": runtime_correlation_claim_display,
                    "sha256": expected_hash,
                    "verified": bool(
                        token
                        and isinstance(expected_hash, str)
                        and hashlib.sha256(token.encode()).hexdigest() == expected_hash
                    ),
                }

    worker_id = _text(getattr(args, "worker_id", None)) or "lane-worker"
    if not _safe_id(worker_id):
        blockers.append(f"{command} needs safe --worker-id")
    requested_backend = _text(getattr(args, "backend", None))
    private_output_ref = _private_ref(getattr(args, "private_output_ref", None), "--private-output-ref", blockers, required=True)
    output_sha256 = _optional_sha256(getattr(args, "output_sha256", None), "--output-sha256", blockers)
    result = _text(getattr(args, "result", None)) or "completed"
    if result not in MANEGE_WORKER_RESULTS:
        blockers.append("--result must be a supported worker result")
    summary = _bounded_text(getattr(args, "summary", None), "--summary", blockers, max_length=240)
    max_changed_files = _positive_int(getattr(args, "max_changed_files", None)) or 100
    expected_current_head_sha = _text(getattr(args, "expected_current_head_sha", None))
    if expected_current_head_sha and not SHA_RE.fullmatch(expected_current_head_sha):
        blockers.append("--expected-current-head-sha must be a 40-character SHA")

    raw_model_evidence = _text(getattr(args, "model_evidence", None))
    raw_cursor_stream = _text(getattr(args, "cursor_stream_json", None))
    expected_cursor_session_id = _bounded_text(
        getattr(args, "expected_cursor_session_id", None),
        "--expected-cursor-session-id",
        blockers,
        max_length=200,
    )
    if role and isinstance(invocation, dict):
        invocation_session = (
            invocation.get("session") if isinstance(invocation.get("session"), dict) else {}
        )
        launched_session_sha256 = _text(invocation_session.get("cursor_session_sha256"))
        if not re.fullmatch(r"[0-9a-f]{64}", launched_session_sha256):
            blockers.append("runtime invocation evidence lacks launched Cursor session binding")
        elif not expected_cursor_session_id or hashlib.sha256(
            expected_cursor_session_id.encode()
        ).hexdigest() != launched_session_sha256:
            blockers.append(
                "expected Cursor session id does not match confirmed runtime invocation"
            )
    role_binding_record: dict[str, Any] | None = None
    model_evidence_summary: dict[str, Any] | None = None
    model_attestation_record: dict[str, Any] | None = None
    if role:
        _, contract_errors = validate_committed_role_contract(repo_root)
        blockers.extend(contract_errors)
        role_binding = canonical_role_bindings().get(role)
        if role_binding is None or role not in {"code_model", "fix_model"}:
            blockers.append("worker actual-model attestation supports only code_model or fix_model")
        else:
            blockers.extend(validate_role_binding(role_binding))
            model_evidence_record, evidence_errors = load_cursor_catalog_evidence(
                repo_root, raw_model_evidence
            )
            blockers.extend(evidence_errors)
            blockers.extend(validate_cursor_catalog_evidence(role_binding, model_evidence_record))
            role_binding_record = sanitize_binding(role_binding)
            role_binding_record["sha256"] = binding_sha256(role_binding)
            if model_evidence_record is not None:
                evidence_sha256 = hashlib.sha256(
                    json.dumps(
                        model_evidence_record,
                        sort_keys=True,
                        separators=(",", ":"),
                    ).encode()
                ).hexdigest()
                model_evidence_summary = {
                    "catalog_verified": model_evidence_record.get("catalog_verified") is True,
                    "selector": _text(model_evidence_record.get("selector")),
                    "catalog_sha256": _text(model_evidence_record.get("catalog_sha256")),
                    "entry_sha256": _text(model_evidence_record.get("entry_sha256")),
                    "evidence_sha256": evidence_sha256,
                }
                if not raw_cursor_stream:
                    blockers.append("role-bound worker output needs --cursor-stream-json")
                if not expected_cursor_session_id:
                    blockers.append("role-bound worker output needs --expected-cursor-session-id")
                if raw_cursor_stream and expected_cursor_session_id:
                    stream_path = Path(raw_cursor_stream).expanduser()
                    if not stream_path.is_absolute():
                        blockers.append(
                            "--cursor-stream-json must be an absolute operator-local private path"
                        )
                    else:
                        model_attestation_record, attestation_errors = attest_cursor_stream_model(
                            stream_path,
                            model_evidence_record,
                            expected_session_id=expected_cursor_session_id,
                        )
                        blockers.extend(attestation_errors)
    elif raw_model_evidence or raw_cursor_stream or expected_cursor_session_id:
        blockers.append(
            "--model-evidence, --cursor-stream-json, and --expected-cursor-session-id require --role"
        )

    confirm_evidence = bool(getattr(args, confirm_attr, False))
    dry_run = bool(getattr(args, "dry_run", False)) or not confirm_evidence
    if confirm_evidence and getattr(args, "dry_run", False):
        warnings.append(f"--dry-run was supplied with {confirm_label}; no worker evidence will be written")

    lane: dict[str, str] = {"id": "unknown", "task": "", "branch": ""}
    launch_id = ""
    handoff_id = ""
    launch_head_sha = ""
    current_head_sha = ""
    launch_status = ""
    raw_manifest = ""
    manifest: dict[str, Any] | None = None
    worktree_root: Path | None = None
    request: dict[str, Any] = {}
    executor_profile: dict[str, Any] = {}
    launch_policy: dict[str, Any] = {}
    runtime_backend = ""
    allowed_paths: list[str] = []
    changed_files: list[str] = []
    evidence_changed_files: list[str] = []
    payload_changed_files: list[str] = []
    out_of_scope: list[str] = []

    if launch:
        if launch.get("kind") != "manege_compagnon_launch_evidence":
            blockers.append("launch evidence kind must be manege_compagnon_launch_evidence")
        launch_status = _text(launch.get("status"))
        if launch_status != "launch_ready":
            blockers.append("launch evidence status must be launch_ready before worker output")
        launch_id = _text(launch.get("launch_id"))
        if not _safe_id(launch_id):
            blockers.append("launch evidence needs safe launch_id")
        handoff_id = _text(launch.get("handoff_id"))
        if handoff_id and not _safe_id(handoff_id):
            blockers.append("launch evidence handoff_id must be safe")
        launch_task = _text(launch.get("task"))
        if report["task"] and launch_task and report["task"] != launch_task:
            blockers.append("launch evidence task must match --task")
        elif not report["task"] and launch_task:
            report["task"] = launch_task
        lane = _lane_from_run_evidence(launch, "launch evidence", blockers)
        launch_head_sha = _text(launch.get("head_sha"))
        if not SHA_RE.fullmatch(launch_head_sha):
            blockers.append("launch evidence head_sha must be a 40-character SHA")
        if expected_launch_head_sha and launch_head_sha and expected_launch_head_sha != launch_head_sha:
            blockers.append("launch evidence head_sha must match --expected-launch-head-sha")

        request_value = launch.get("request")
        if isinstance(request_value, dict):
            request = request_value
            allowed_paths = _bounded_text_list(request.get("allowed_paths"), "launch request allowed_paths", blockers, max_items=30, max_length=200)
            for path in allowed_paths:
                _validate_relative_path(path, "launch request allowed_paths", blockers)
        else:
            blockers.append("launch evidence needs request mapping")

        executor_profile_value = launch.get("executor_profile")
        if isinstance(executor_profile_value, dict):
            executor_profile = executor_profile_value
        else:
            blockers.append("launch evidence needs executor_profile mapping")
        launch_policy_value = launch.get("launch_policy")
        if isinstance(launch_policy_value, dict):
            launch_policy = launch_policy_value
            runtime_backend = _text(launch_policy.get("runtime_backend"))
            if runtime_backend not in MANEGE_RUNTIME_BACKENDS:
                blockers.append("launch evidence runtime_backend must be supported")
            if launch_policy.get("launch_authorized") is not True:
                blockers.append("launch evidence must have launch_policy.launch_authorized true")
            if _text(launch_policy.get("external_worker_output_expected")) != "private_ref_only":
                blockers.append("launch evidence must expect private-ref worker output")
        else:
            blockers.append("launch evidence needs launch_policy mapping")
        if requested_backend and runtime_backend and requested_backend != runtime_backend:
            blockers.append("--backend must match launch evidence runtime_backend")
        elif requested_backend and requested_backend not in MANEGE_RUNTIME_BACKENDS:
            blockers.append("--backend must be supported")

        raw_manifest = _text(launch.get("manifest"))
        if not raw_manifest:
            blockers.append("launch evidence needs manifest path")
        else:
            manifest_path = _lane_manifest_path(repo_root, raw_manifest, blockers)
            if manifest_path:
                manifest = _load_json_mapping(manifest_path, "lane manifest", blockers)
                worktree_root = _worktree_root_from_manifest_path(manifest_path, blockers)
        if manifest:
            if manifest.get("kind") != "manege_lane_manifest":
                blockers.append("lane manifest kind must be manege_lane_manifest")
            manifest_lane = manifest.get("lane")
            if not isinstance(manifest_lane, dict):
                blockers.append("lane manifest needs lane mapping")
            else:
                manifest_lane_id = _text(manifest_lane.get("id"))
                manifest_lane_branch = _text(manifest_lane.get("branch"))
                if manifest_lane_id and manifest_lane_id != lane["id"]:
                    blockers.append("lane manifest id must match launch evidence lane id")
                if manifest_lane_branch and manifest_lane_branch != lane["branch"]:
                    blockers.append("lane manifest branch must match launch evidence lane branch")
        if worktree_root:
            try:
                _git_output(worktree_root, "rev-parse", "--is-inside-work-tree")
                current_head_sha = _git_output(worktree_root, "rev-parse", "HEAD")
            except subprocess.CalledProcessError:
                blockers.append("lane worktree HEAD is not resolvable for worker output")
            if expected_current_head_sha and current_head_sha and expected_current_head_sha != current_head_sha:
                blockers.append("lane worktree HEAD must match --expected-current-head-sha")
            if current_head_sha:
                changed_files = _changed_files_since_head(worktree_root, launch_head_sha, blockers)
                evidence_dir = _text(manifest.get("evidence_dir") if manifest else "")
                evidence_changed_files, payload_changed_files = _split_evidence_changed_files(changed_files, evidence_dir)
                if len(payload_changed_files) > max_changed_files:
                    blockers.append(f"worker changed files exceed --max-changed-files: {len(payload_changed_files)}")
                out_of_scope = _out_of_scope_files(payload_changed_files, allowed_paths)
                if out_of_scope:
                    blockers.append(f"worker changed files outside launch allowed paths: {', '.join(out_of_scope)}")

    backend_key = requested_backend or runtime_backend
    if role and backend_key != "cursor-composer":
        blockers.append("role-bound actual-model attestation requires the cursor-composer backend")
    runtime_adapter_contract: dict[str, Any] | None = None
    if runtime_adapter:
        contract_blocker_count = len(blockers)
        runtime_adapter_contract = _runtime_adapter_contract(backend_key, executor_profile, blockers)
        checks.append(
            _check(
                "manege_runtime_adapter_contract",
                "blocked" if len(blockers) > contract_blocker_count else "passed",
                backend_key or "missing",
            )
        )
    worker_path = launch_path.with_name(f"worker-{worker_id}.json") if launch_path else None
    worker_display = _lane_worker_output_evidence_display(raw_launch, worker_id) if raw_launch else None
    worker_status = "planned" if dry_run else "worker_output_ready" if result == "completed" else "worker_output_reported"
    worker_record = {
        "schema_version": "0.1",
        "kind": "manege_runtime_worker_output_evidence",
        "worker_id": worker_id,
        "status": worker_status,
        "result": result,
        "task": report["task"],
        "launch_evidence": raw_launch or None,
        "launch_id": launch_id or None,
        "handoff_id": handoff_id or None,
        "lane": lane,
        "manifest": raw_manifest or None,
        "launch_head_sha": launch_head_sha or None,
        "current_head_sha": current_head_sha or None,
        "backend": {
            "key": backend_key or None,
            "source": "runtime_adapter_contract" if runtime_adapter else "launch_evidence",
            "runtime_policy": "external_private_runtime",
        },
        "request": request,
        "executor_profile": executor_profile,
        "private_output": {
            "ref": private_output_ref or None,
            "sha256": output_sha256 or None,
            "summary": summary or None,
            "role": "evidence",
        },
        "changed_files": payload_changed_files,
        "evidence_changed_files": evidence_changed_files,
        "out_of_scope_files": out_of_scope,
        "limits": {
            "max_changed_files": max_changed_files,
        },
        "created_at": datetime.now(UTC).replace(microsecond=0).isoformat(),
        "worker_authority": {
            "worker_output_role": "evidence",
            "merge_authority": "none",
            "publish_authority": "none",
            "review_required_before_integration": True,
        },
        "private_boundary": {
            "committed_command_material": False,
            "transcript": "private_ref_only",
            "host_runtime_details": "operator_local_only",
            "raw_worker_output": "not_committed",
            "raw_cursor_stream": "not_committed",
        },
        "safety_boundary": {
            "worker_output_evidence_written": False,
            "speculoos_executor_spawned": False,
            "speculoos_host_session_spawned": False,
            "speculoos_shell_command_executed": False,
            "speculoos_provider_call_performed": False,
            "branch_pushed": False,
            "pull_request_opened": False,
            "merge_performed": False,
            "release_performed": False,
        },
    }
    if runtime_adapter:
        worker_record["runtime_adapter"] = runtime_adapter_contract
        worker_record["safety_boundary"]["runtime_adapter_evidence_written"] = False
    if role:
        worker_record["role_binding"] = role_binding_record
        worker_record["model_evidence"] = model_evidence_summary
        worker_record["model_attestation"] = model_attestation_record
        worker_record["runtime_correlation"] = runtime_correlation_record
    if not blockers and not dry_run:
        assert worker_path is not None
        if role:
            assert runtime_correlation_claim_path is not None
            assert runtime_correlation_record is not None
            claim_record = {
                "schema_version": "0.1",
                "kind": "manege_runtime_correlation_consumption_evidence",
                "status": "consumed",
                "task": report["task"],
                "invocation_evidence": invocation_arg,
                "worker_evidence": worker_display,
                "worker_id": worker_id,
                "runtime_correlation_sha256": runtime_correlation_record["sha256"],
                "created_at": worker_record["created_at"],
                "safety_boundary": {
                    "atomic_single_use_claim": True,
                    "raw_token_committed": False,
                },
            }
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
            runtime_correlation_claim_path.parent.mkdir(parents=True, exist_ok=True)
            try:
                fd = os.open(runtime_correlation_claim_path, flags, 0o644)
            except FileExistsError:
                blockers.append("runtime correlation token has already been consumed")
            except OSError as exc:
                blockers.append(f"runtime correlation token consumption claim failed: {exc}")
            else:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(json.dumps(claim_record, indent=2, sort_keys=True) + "\n")
                    handle.flush()
                    os.fsync(handle.fileno())
                runtime_correlation_record["consumed"] = True
                worker_record["safety_boundary"]["runtime_correlation_consumed"] = True
        if blockers:
            worker_record["status"] = "blocked"
        else:
            worker_record["safety_boundary"]["worker_output_evidence_written"] = True
            if runtime_adapter:
                worker_record["safety_boundary"]["runtime_adapter_evidence_written"] = True
            worker_path.parent.mkdir(parents=True, exist_ok=True)
            worker_path.write_text(json.dumps(worker_record, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    checks.append(_check(write_gate_check, "passed" if confirm_evidence else "info", confirm_label if confirm_evidence else "dry-run by default"))
    checks.append(_check("manege_worker_output_private_ref", "passed" if private_output_ref.startswith("openclaw-private://") else "blocked", "private-ref-only"))
    checks.append(_check("manege_worker_output_scope", "blocked" if out_of_scope else "passed", ", ".join(out_of_scope) if out_of_scope else "allowed paths respected"))
    checks.append(_check(no_spawn_check, "passed", "worker output evidence only"))
    fact_prefix = "manege_runtime_adapter" if runtime_adapter else "manege_worker_output"
    facts[f"{fact_prefix}_dry_run"] = "true" if dry_run else "false"
    facts[f"{fact_prefix}_backend"] = backend_key or "missing"
    facts[f"{fact_prefix}_changed_files"] = str(len(payload_changed_files))
    facts[f"{fact_prefix}_result"] = result

    report.update(
        {
            "status": "blocked" if blockers else worker_status,
            "dry_run": dry_run,
            "launch_evidence": raw_launch or None,
            "worker_id": worker_id,
            "lane": lane,
            "manifest": raw_manifest or None,
            "worktree_path": str(worktree_root) if worktree_root else None,
            "launch_head_sha": launch_head_sha or None,
            "current_head_sha": current_head_sha or None,
            "backend": worker_record["backend"],
            "private_output": worker_record["private_output"],
            "runtime_adapter": runtime_adapter_contract,
            "role_binding": role_binding_record,
            "model_evidence": model_evidence_summary,
            "model_attestation": model_attestation_record,
            "changed_files": payload_changed_files,
            "evidence_changed_files": evidence_changed_files,
            "out_of_scope_files": out_of_scope,
            "worker_evidence_file": worker_display,
            "worker_authority": worker_record["worker_authority"],
            "write_boundary": {
                "worker_output_evidence_written": bool(not blockers and not dry_run),
                "runtime_adapter_evidence_written": bool(runtime_adapter and not blockers and not dry_run),
                "speculoos_executor_spawned": False,
                "speculoos_host_session_spawned": False,
                "speculoos_shell_command_executed": False,
                "branch_pushed": False,
                "pull_request_opened": False,
                "merge_performed": False,
                "release_performed": False,
                "external_calls": False,
                "speculoos_provider_call_performed": False,
            },
        }
    )
    emit_report(report, bool(getattr(args, "json", False)))
    return 1 if blockers else 0


def _manege_worker_output(args: Namespace) -> int:
    return _collect_manege_worker_output(
        args,
        command="manege worker-output",
        confirm_attr="confirm_worker_output",
        confirm_label="--confirm-worker-output",
        write_gate_check="manege_worker_output_write_gate",
        no_spawn_check="manege_worker_output_no_speculoos_spawn",
    )


def _manege_runtime_adapter(args: Namespace) -> int:
    return _collect_manege_worker_output(
        args,
        command="manege runtime-adapter",
        confirm_attr="confirm_runtime_adapter",
        confirm_label="--confirm-runtime-adapter",
        write_gate_check="manege_runtime_adapter_write_gate",
        no_spawn_check="manege_runtime_adapter_no_speculoos_spawn",
        runtime_adapter=True,
    )


def _manege_runtime_invoke(args: Namespace) -> int:
    report, facts, warnings, blockers, checks = _base_report(args, "manege runtime-invoke")
    repo_root = Path(report["repo"])
    role = _text(getattr(args, "role", None))
    requested_session_backend = _text(getattr(args, "session_backend", None))
    session_backend = requested_session_backend or ("tmux" if role else "local-command")
    session_id = _text(getattr(args, "session_id", None))
    raw_model_evidence = _text(getattr(args, "model_evidence", None))
    role_binding = None
    role_binding_record: dict[str, Any] | None = None
    model_evidence_record: dict[str, Any] | None = None
    model_evidence_digest: str | None = None
    model_selector = ""
    if role:
        _, contract_errors = validate_committed_role_contract(repo_root)
        blockers.extend(contract_errors)
        role_binding = canonical_role_bindings().get(role)
        if role_binding is None:
            blockers.append("unknown role binding")
        elif role == "review_model":
            blockers.append("manege runtime-invoke cannot execute review_model; use request-review for Mergeguez")
        else:
            if session_backend != role_binding.session_backend:
                blockers.append(
                    f"{role} requires the committed {role_binding.session_backend} session backend"
                )
            blockers.extend(validate_role_binding(role_binding))
            model_evidence_record, evidence_errors = load_cursor_catalog_evidence(repo_root, raw_model_evidence)
            blockers.extend(evidence_errors)
            blockers.extend(validate_cursor_catalog_evidence(role_binding, model_evidence_record))
            role_binding_record = sanitize_binding(role_binding)
            role_binding_record["sha256"] = binding_sha256(role_binding)
            if model_evidence_record is not None:
                model_selector = _text(model_evidence_record.get("selector"))
                model_evidence_digest = hashlib.sha256(
                    json.dumps(model_evidence_record, sort_keys=True, separators=(",", ":")).encode()
                ).hexdigest()
        if session_backend == "tmux" and not session_id:
            blockers.append("tmux role-bound invocation needs --session-id")
    elif requested_session_backend or session_id or raw_model_evidence:
        warnings.append("session backend without role is legacy-compatible and not role-bound")
    raw_launch = _text(getattr(args, "launch_evidence", None))
    if not raw_launch:
        blockers.append("manege runtime-invoke needs --launch-evidence")
    launch_path = _lane_launch_evidence_path(repo_root, raw_launch, blockers) if raw_launch else None
    launch = _load_json_mapping(launch_path, "launch evidence", blockers) if launch_path else None

    invoke_id = _text(getattr(args, "invoke_id", None)) or "lane-invoke"
    if not _safe_id(invoke_id):
        blockers.append("manege runtime-invoke needs safe --invoke-id")
    requested_backend = _text(getattr(args, "backend", None))
    command_profile = _text(getattr(args, "command_profile", None))
    if command_profile and command_profile not in MANEGE_RUNTIME_COMMAND_PROFILES:
        blockers.append("--command-profile must be supported")
    operator_command = _text(getattr(args, "operator_command", None))
    raw_operator_command_ref = _text(getattr(args, "operator_command_ref", None))
    raw_private_output_ref = _text(getattr(args, "private_output_ref", None))
    profile_runner = (
        _bounded_text(getattr(args, "profile_runner", None), "--profile-runner", blockers, max_length=500)
        or DEFAULT_MANEGE_RUNTIME_PROFILE_RUNNER
    )
    check_profile_runner = bool(getattr(args, "check_profile_runner", False))
    profile_session_ref = _private_ref(
        getattr(args, "profile_session_ref", None),
        "--profile-session-ref",
        blockers,
    )
    summary = _bounded_text(getattr(args, "summary", None), "--summary", blockers, max_length=240)
    timeout_seconds = _positive_int(getattr(args, "timeout_seconds", None)) or 120
    max_output_bytes = _positive_int(getattr(args, "max_output_bytes", None)) or 12000
    max_changed_files = _positive_int(getattr(args, "max_changed_files", None)) or 100
    expected_launch_head_sha = _text(getattr(args, "expected_launch_head_sha", None))
    if expected_launch_head_sha and not SHA_RE.fullmatch(expected_launch_head_sha):
        blockers.append("--expected-launch-head-sha must be a 40-character SHA")
    expected_current_head_sha = _text(getattr(args, "expected_current_head_sha", None))
    if expected_current_head_sha and not SHA_RE.fullmatch(expected_current_head_sha):
        blockers.append("--expected-current-head-sha must be a 40-character SHA")

    confirm_invoke = bool(getattr(args, "confirm_invoke", False))
    dry_run = bool(getattr(args, "dry_run", False)) or not confirm_invoke
    if confirm_invoke and getattr(args, "dry_run", False):
        warnings.append("--dry-run was supplied with --confirm-invoke; no runtime command will be executed")
    if operator_command and command_profile:
        blockers.append("use either --operator-command or --command-profile, not both")
    if confirm_invoke and not (operator_command or command_profile):
        blockers.append("manege runtime-invoke needs --operator-command or --command-profile when --confirm-invoke is used")
    raw_invocation_cursor_stream = _text(getattr(args, "cursor_stream_json", None))
    private_stream_path: Path | None = None
    if role and confirm_invoke and not dry_run:
        if not raw_invocation_cursor_stream:
            blockers.append("role-bound runtime invocation needs --cursor-stream-json")
        else:
            private_stream_path = Path(raw_invocation_cursor_stream).expanduser()
            if not private_stream_path.is_absolute():
                blockers.append("--cursor-stream-json must be an absolute operator-local private path")
            elif private_stream_path.exists():
                blockers.append("--cursor-stream-json must identify a new private output file")
            elif not private_stream_path.parent.is_dir():
                blockers.append("--cursor-stream-json parent directory must already exist")
    elif raw_invocation_cursor_stream and not role:
        blockers.append("--cursor-stream-json requires a role-bound runtime invocation")

    lane: dict[str, str] = {"id": "unknown", "task": "", "branch": ""}
    launch_id = ""
    launch_head_sha = ""
    current_head_sha = ""
    raw_manifest = ""
    manifest: dict[str, Any] | None = None
    worktree_root: Path | None = None
    request: dict[str, Any] = {}
    executor_profile: dict[str, Any] = {}
    launch_policy: dict[str, Any] = {}
    runtime_backend = ""
    allowed_paths: list[str] = []
    before_payload_changed_files: list[str] = []
    before_evidence_changed_files: list[str] = []
    changed_files: list[str] = []
    evidence_changed_files: list[str] = []
    payload_changed_files: list[str] = []
    out_of_scope: list[str] = []
    operator_command_ref_defaulted = False
    private_output_ref_defaulted = False

    if launch:
        if launch.get("kind") != "manege_compagnon_launch_evidence":
            blockers.append("launch evidence kind must be manege_compagnon_launch_evidence")
        if _text(launch.get("status")) != "launch_ready":
            blockers.append("launch evidence status must be launch_ready before runtime invocation")
        launch_id = _text(launch.get("launch_id"))
        if not _safe_id(launch_id):
            blockers.append("launch evidence needs safe launch_id")
        launch_task = _text(launch.get("task"))
        if report["task"] and launch_task and report["task"] != launch_task:
            blockers.append("launch evidence task must match --task")
        elif not report["task"] and launch_task:
            report["task"] = launch_task
        lane = _lane_from_run_evidence(launch, "launch evidence", blockers)
        launch_head_sha = _text(launch.get("head_sha"))
        if not SHA_RE.fullmatch(launch_head_sha):
            blockers.append("launch evidence head_sha must be a 40-character SHA")
        if expected_launch_head_sha and launch_head_sha and expected_launch_head_sha != launch_head_sha:
            blockers.append("launch evidence head_sha must match --expected-launch-head-sha")

        request_value = launch.get("request")
        if isinstance(request_value, dict):
            request = request_value
            allowed_paths = _bounded_text_list(request.get("allowed_paths"), "launch request allowed_paths", blockers, max_items=30, max_length=200)
            for path in allowed_paths:
                _validate_relative_path(path, "launch request allowed_paths", blockers)
        else:
            blockers.append("launch evidence needs request mapping")

        executor_profile_value = launch.get("executor_profile")
        if isinstance(executor_profile_value, dict):
            executor_profile = executor_profile_value
        else:
            blockers.append("launch evidence needs executor_profile mapping")
        launch_policy_value = launch.get("launch_policy")
        if isinstance(launch_policy_value, dict):
            launch_policy = launch_policy_value
            runtime_backend = _text(launch_policy.get("runtime_backend"))
            if runtime_backend not in MANEGE_RUNTIME_BACKENDS:
                blockers.append("launch evidence runtime_backend must be supported")
            if launch_policy.get("launch_authorized") is not True:
                blockers.append("launch evidence must have launch_policy.launch_authorized true")
            if _text(launch_policy.get("external_worker_output_expected")) != "private_ref_only":
                blockers.append("launch evidence must expect private-ref worker output")
        else:
            blockers.append("launch evidence needs launch_policy mapping")
        if requested_backend and runtime_backend and requested_backend != runtime_backend:
            blockers.append("--backend must match launch evidence runtime_backend")
        elif requested_backend and requested_backend not in MANEGE_RUNTIME_BACKENDS:
            blockers.append("--backend must be supported")

        raw_manifest = _text(launch.get("manifest"))
        if not raw_manifest:
            blockers.append("launch evidence needs manifest path")
        else:
            manifest_path = _lane_manifest_path(repo_root, raw_manifest, blockers)
            if manifest_path:
                manifest = _load_json_mapping(manifest_path, "lane manifest", blockers)
                worktree_root = _worktree_root_from_manifest_path(manifest_path, blockers)
        if manifest:
            if manifest.get("kind") != "manege_lane_manifest":
                blockers.append("lane manifest kind must be manege_lane_manifest")
            manifest_lane = manifest.get("lane")
            if not isinstance(manifest_lane, dict):
                blockers.append("lane manifest needs lane mapping")
            else:
                manifest_lane_id = _text(manifest_lane.get("id"))
                manifest_lane_branch = _text(manifest_lane.get("branch"))
                if manifest_lane_id and manifest_lane_id != lane["id"]:
                    blockers.append("lane manifest id must match launch evidence lane id")
                if manifest_lane_branch and manifest_lane_branch != lane["branch"]:
                    blockers.append("lane manifest branch must match launch evidence lane branch")
        if worktree_root:
            try:
                _git_output(worktree_root, "rev-parse", "--is-inside-work-tree")
                current_head_sha = _git_output(worktree_root, "rev-parse", "HEAD")
            except subprocess.CalledProcessError:
                blockers.append("lane worktree HEAD is not resolvable for runtime invocation")
            if current_head_sha and launch_head_sha and current_head_sha != launch_head_sha:
                blockers.append("lane worktree HEAD must match launch evidence head_sha before runtime invocation")
            if expected_current_head_sha and current_head_sha and expected_current_head_sha != current_head_sha:
                blockers.append("lane worktree HEAD must match --expected-current-head-sha")
            if current_head_sha and launch_head_sha:
                before_changed_files = _changed_files_since_head(worktree_root, launch_head_sha, blockers)
                evidence_dir = _text(manifest.get("evidence_dir") if manifest else "")
                before_evidence_changed_files, before_payload_changed_files = _split_evidence_changed_files(before_changed_files, evidence_dir)
                if before_payload_changed_files:
                    blockers.append("runtime invocation requires a clean payload before operator command execution")

    backend_key = requested_backend or runtime_backend
    if role_binding and backend_key and backend_key != "cursor-composer":
        blockers.append("code_model and fix_model require the cursor-composer runtime backend")
    contract_blocker_count = len(blockers)
    runtime_adapter_contract = _runtime_adapter_contract(backend_key, executor_profile, blockers)
    checks.append(
        _check(
            "manege_runtime_invoke_contract",
            "blocked" if len(blockers) > contract_blocker_count else "passed",
            backend_key or "missing",
        )
    )
    profile_blocker_count = len(blockers)
    command_profile_contract = _runtime_command_profile_contract(command_profile, backend_key, executor_profile, blockers)
    if command_profile_contract and not requested_backend:
        backend_key = _text(command_profile_contract.get("backend")) or backend_key
    if command_profile_contract:
        if not raw_operator_command_ref:
            raw_operator_command_ref = _default_runtime_profile_private_ref(
                _text(getattr(args, "repo_slug", None)),
                report["task"],
                lane,
                invoke_id,
                command_profile_contract,
                "default_command_ref_suffix",
            )
            operator_command_ref_defaulted = True
        if not raw_private_output_ref:
            raw_private_output_ref = _default_runtime_profile_private_ref(
                _text(getattr(args, "repo_slug", None)),
                report["task"],
                lane,
                invoke_id,
                command_profile_contract,
                "default_output_ref_suffix",
            )
            private_output_ref_defaulted = True
    operator_command_ref = _private_ref(
        raw_operator_command_ref,
        "--operator-command-ref",
        blockers,
        required=True,
    )
    private_output_ref = _private_ref(
        raw_private_output_ref,
        "--private-output-ref",
        blockers,
        required=True,
    )
    if command_profile_contract and not operator_command:
        operator_command = _runtime_profile_launcher_command(
            profile_contract=command_profile_contract,
            profile_runner=profile_runner,
            raw_launch=raw_launch,
            task=report["task"],
            lane=lane,
            invoke_id=invoke_id,
            backend_key=backend_key,
            operator_command_ref=operator_command_ref,
            private_output_ref=private_output_ref,
            profile_session_ref=profile_session_ref,
            model_selector=model_selector if role_binding else "",
            blockers=blockers,
        )
    if role_binding and operator_command:
        _runtime_command_model_selector(
            operator_command,
            command_profile=bool(command_profile_contract),
            expected_selector=model_selector,
            blockers=blockers,
        )
    command_profile_record = None
    if command_profile_contract:
        command_profile_record = {
            "key": command_profile_contract["key"],
            "backend": command_profile_contract["backend"],
            "launcher_contract": command_profile_contract["launcher_contract"],
            "supported_compagnons": command_profile_contract["supported_compagnons"],
            "operator_command_source": "command_profile",
            "operator_command_ref_defaulted": operator_command_ref_defaulted,
            "private_output_ref_defaulted": private_output_ref_defaulted,
            "generated_argv": "not_committed",
            "runner_path": "not_committed",
            "session_ref": profile_session_ref or None,
        }
    profile_runner_status = _runtime_profile_runner_check(
        profile_runner,
        bool(command_profile_contract and check_profile_runner),
    )
    checks.append(_check("manege_runtime_invoke_write_gate", "passed" if confirm_invoke else "info", "--confirm-invoke" if confirm_invoke else "dry-run by default"))
    checks.append(_check("manege_runtime_invoke_private_refs", "passed" if operator_command_ref.startswith("openclaw-private://") and private_output_ref.startswith("openclaw-private://") else "blocked", "private-ref-only"))
    if role:
        role_errors = [item for item in blockers if "role" in item or "model" in item or "Cursor" in item or "catalog" in item or "tmux" in item]
        checks.append(
            _check(
                "manege_runtime_invoke_role_binding",
                "blocked" if role_errors else "passed",
                role_binding_record["sha256"] if role_binding_record else role,
            )
        )
    checks.append(
        _check(
            "manege_runtime_invoke_command_profile",
            "blocked" if len(blockers) > profile_blocker_count else "passed" if command_profile_contract else "info",
            command_profile or "explicit operator command",
        )
    )
    if check_profile_runner and command_profile_contract:
        checks.append(
            _check(
                "manege_runtime_invoke_profile_runner_check",
                "passed" if profile_runner_status.get("available") else "blocked",
                _text(profile_runner_status.get("resolution")),
            )
        )
        if not profile_runner_status.get("available"):
            blockers.append("profile runner availability check failed")
    elif check_profile_runner:
        warnings.append("--check-profile-runner only applies with --command-profile")

    invoke_path = launch_path.with_name(f"invoke-{invoke_id}.json") if launch_path else None
    invoke_display = _lane_runtime_invoke_evidence_display(raw_launch, invoke_id) if raw_launch else None
    command_result: dict[str, Any] | None = None
    tmux_result: dict[str, Any] | None = None
    runtime_correlation_token = secrets.token_urlsafe(32) if role_binding and session_backend == "tmux" and not dry_run else ""
    runtime_correlation_sha256 = hashlib.sha256(runtime_correlation_token.encode()).hexdigest() if runtime_correlation_token else None
    launched_cursor_session: dict[str, Any] | None = None
    if not blockers and not dry_run and worktree_root:
        if role_binding and session_backend == "tmux":
            try:
                runtime_argv = shlex.split(operator_command)
            except ValueError as exc:
                blockers.append(f"generated operator command must parse as argv: {exc}")
                runtime_argv = []
            if runtime_argv:
                assert private_stream_path is not None
                tmux_result = launch_tmux(
                    session_id,
                    worktree_root,
                    runtime_argv,
                    timeout_seconds=timeout_seconds,
                    confirm=True,
                    environment={"SPECULOOS_RUNTIME_CORRELATION_TOKEN": runtime_correlation_token},
                    output_path=private_stream_path,
                )
                if tmux_result.get("status") == "started":
                    capture_errors: list[str] = []
                    deadline = time.monotonic() + min(timeout_seconds, 30)
                    while time.monotonic() < deadline:
                        launched_cursor_session, capture_errors = (
                            capture_cursor_stream_invocation_session(
                                private_stream_path,
                                model_evidence_record,
                            )
                        )
                        if launched_cursor_session is not None:
                            break
                        time.sleep(0.05)
                    if launched_cursor_session is None:
                        blockers.extend(
                            capture_errors
                            or [
                                "launched Cursor runtime did not emit a verifiable system/init event"
                            ]
                        )
                command_result = {
                    "argv_count": len(runtime_argv),
                    "status": "passed" if tmux_result.get("status") == "started" else "failed",
                    "returncode": 0 if tmux_result.get("status") == "started" else None,
                    "stdout_bytes": 0,
                    "stderr_bytes": 0,
                    "stdout_sha256": None,
                    "stderr_sha256": None,
                    "stdout_truncated": False,
                    "stderr_truncated": False,
                }
        else:
            command_result = _run_private_runtime_command(worktree_root, operator_command, timeout_seconds, max_output_bytes)
        if command_result is None:
            blockers.append("operator runtime command was not started")
        elif command_result["status"] != "passed":
            if tmux_result and tmux_result.get("error"):
                blockers.append(f"operator runtime command failed: {tmux_result['error']}")
            else:
                blockers.append(f"operator runtime command {command_result['status']}")
        if launch_head_sha:
            changed_files = _changed_files_since_head(worktree_root, launch_head_sha, blockers)
            evidence_dir = _text(manifest.get("evidence_dir") if manifest else "")
            evidence_changed_files, payload_changed_files = _split_evidence_changed_files(changed_files, evidence_dir)
            if len(payload_changed_files) > max_changed_files:
                blockers.append(f"runtime invocation changed files exceed --max-changed-files: {len(payload_changed_files)}")
            out_of_scope = _out_of_scope_files(payload_changed_files, allowed_paths)
            if out_of_scope:
                blockers.append(f"runtime invocation changed files outside launch allowed paths: {', '.join(out_of_scope)}")

    invocation_status = "planned" if dry_run else "runtime_invoked" if not blockers else "runtime_invocation_blocked"
    invocation_record = {
        "schema_version": "0.1",
        "kind": "manege_runtime_invocation_evidence",
        "invoke_id": invoke_id,
        "status": invocation_status,
        "task": report["task"],
        "launch_evidence": raw_launch or None,
        "launch_id": launch_id or None,
        "lane": lane,
        "manifest": raw_manifest or None,
        "launch_head_sha": launch_head_sha or None,
        "current_head_sha": current_head_sha or None,
        "backend": {
            "key": backend_key or None,
            "source": "runtime_invocation_contract",
            "runtime_policy": "operator_local_private_runtime",
        },
        "runtime_adapter": runtime_adapter_contract,
        "role_binding": role_binding_record,
        "model_evidence": {
            "ref": raw_model_evidence or None,
            "sha256": model_evidence_digest,
            "catalog_verified": bool(model_evidence_record and model_evidence_record.get("catalog_verified") is True),
        },
        "runtime_correlation": {
            "sha256": runtime_correlation_sha256,
            "environment": "SPECULOOS_RUNTIME_CORRELATION_TOKEN" if runtime_correlation_sha256 else None,
        },
        "session": {
            "backend": session_backend if role_binding else None,
            "id": session_id or None,
            "status": tmux_result.get("status") if tmux_result else "not_started",
            "argv_sha256": tmux_result.get("argv_sha256") if tmux_result else None,
            "workdir_sha256": tmux_result.get("workdir_sha256") if tmux_result else None,
            "timeout_seconds": tmux_result.get("timeout_seconds") if tmux_result else None,
            "cursor_session_sha256": (
                launched_cursor_session.get("cursor_session_sha256")
                if launched_cursor_session
                else None
            ),
            "cursor_init_attested": bool(launched_cursor_session),
        },
        "command_profile": command_profile_record,
        "profile_runner_check": profile_runner_status,
        "request": request,
        "executor_profile": executor_profile,
        "operator_command": {
            "ref": operator_command_ref or None,
            "source": "command_profile" if command_profile_record else "explicit_operator_command",
            "profile": command_profile_record["key"] if command_profile_record else None,
            "argv_count": command_result.get("argv_count") if command_result else None,
            "status": command_result.get("status") if command_result else "not_executed",
            "returncode": command_result.get("returncode") if command_result else None,
            "stdout_bytes": command_result.get("stdout_bytes") if command_result else 0,
            "stderr_bytes": command_result.get("stderr_bytes") if command_result else 0,
            "stdout_sha256": command_result.get("stdout_sha256") if command_result else None,
            "stderr_sha256": command_result.get("stderr_sha256") if command_result else None,
            "stdout_truncated": bool(command_result.get("stdout_truncated")) if command_result else False,
            "stderr_truncated": bool(command_result.get("stderr_truncated")) if command_result else False,
        },
        "private_output": {
            "ref": private_output_ref or None,
            "summary": summary or None,
            "role": "worker_transcript_private_ref",
        },
        "before_payload_changed_files": before_payload_changed_files,
        "before_evidence_changed_files": before_evidence_changed_files,
        "changed_files": payload_changed_files,
        "evidence_changed_files": evidence_changed_files,
        "out_of_scope_files": out_of_scope,
        "limits": {
            "timeout_seconds": timeout_seconds,
            "max_output_bytes": max_output_bytes,
            "max_changed_files": max_changed_files,
        },
        "created_at": datetime.now(UTC).replace(microsecond=0).isoformat(),
        "private_boundary": {
            "committed_command_material": False,
            "generated_operator_command": "not_committed" if command_profile_record else None,
            "profile_runner_path": "not_committed" if command_profile_record else None,
            "raw_operator_command": "not_committed",
            "raw_stdout": "not_committed",
            "raw_stderr": "not_committed",
            "transcript": "private_ref_only",
            "host_runtime_details": "operator_local_only",
        },
        "next_evidence": {
            "worker_output_required": True,
            "accepted_by_integration": False,
            "expected_command": "manege runtime-adapter or manege worker-output must record private output and changed files before admission",
        },
        "safety_boundary": {
            "runtime_invocation_evidence_written": False,
            "session_start_confirmed": bool(tmux_result and tmux_result.get("status") == "started"),
            "cursor_init_attested": bool(launched_cursor_session),
            "speculoos_operator_command_executed": bool(command_result),
            "speculoos_provider_call_performed": False,
            "operator_runtime_may_call_provider": bool(command_result),
            "branch_pushed": False,
            "pull_request_opened": False,
            "merge_performed": False,
            "release_performed": False,
        },
    }
    evidence_written = bool(not dry_run and command_result and invoke_path)
    if evidence_written:
        assert invoke_path is not None
        invocation_record["safety_boundary"]["runtime_invocation_evidence_written"] = True
        invoke_path.parent.mkdir(parents=True, exist_ok=True)
        invoke_path.write_text(json.dumps(invocation_record, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    checks.append(_check("manege_runtime_invoke_scope", "blocked" if out_of_scope else "passed", ", ".join(out_of_scope) if out_of_scope else "allowed paths respected"))
    checks.append(_check("manege_runtime_invoke_raw_output_boundary", "passed", "raw command and output not committed"))
    facts["manege_runtime_invoke_dry_run"] = "true" if dry_run else "false"
    facts["manege_runtime_invoke_backend"] = backend_key or "missing"
    facts["manege_runtime_invoke_role"] = role or "legacy-unbound"
    facts["manege_runtime_invoke_session_backend"] = session_backend if role else "legacy-direct"
    facts["manege_runtime_invoke_model_evidence"] = model_evidence_digest or "missing"
    facts["manege_runtime_invoke_command_profile"] = command_profile or "none"
    facts["manege_runtime_invoke_profile_runner_check"] = _text(profile_runner_status.get("resolution"))
    facts["manege_runtime_invoke_changed_files"] = str(len(payload_changed_files))

    report.update(
        {
            "status": "blocked" if blockers else invocation_status,
            "dry_run": dry_run,
            "launch_evidence": raw_launch or None,
            "invoke_id": invoke_id,
            "lane": lane,
            "manifest": raw_manifest or None,
            "worktree_path": str(worktree_root) if worktree_root else None,
            "launch_head_sha": launch_head_sha or None,
            "current_head_sha": current_head_sha or None,
            "backend": invocation_record["backend"],
            "runtime_adapter": runtime_adapter_contract,
            "role_binding": role_binding_record,
            "model_evidence": invocation_record["model_evidence"],
            "session": invocation_record["session"],
            "command_profile": command_profile_record,
            "profile_runner_check": profile_runner_status,
            "operator_command": invocation_record["operator_command"],
            "private_output": invocation_record["private_output"],
            "before_payload_changed_files": before_payload_changed_files,
            "changed_files": payload_changed_files,
            "evidence_changed_files": evidence_changed_files,
            "out_of_scope_files": out_of_scope,
            "invocation_evidence_file": invoke_display,
            "next_evidence": invocation_record["next_evidence"],
            "write_boundary": {
                "runtime_invocation_evidence_written": evidence_written,
                "speculoos_operator_command_executed": bool(command_result),
                "speculoos_provider_call_performed": False,
                "raw_command_committed": False,
                "raw_output_committed": False,
                "branch_pushed": False,
                "pull_request_opened": False,
                "merge_performed": False,
                "release_performed": False,
            },
        }
    )
    emit_report(report, bool(getattr(args, "json", False)))
    return 1 if blockers else 0


def _manege_admit_worker(args: Namespace) -> int:
    report, facts, warnings, blockers, checks = _base_report(args, "manege admit-worker")
    repo_root = Path(report["repo"])
    raw_worker = _text(getattr(args, "worker_output_evidence", None))
    if not raw_worker:
        blockers.append("manege admit-worker needs --worker-output-evidence")
    worker_path = _lane_worker_output_evidence_path(repo_root, raw_worker, blockers) if raw_worker else None
    worker = _load_json_mapping(worker_path, "worker output evidence", blockers) if worker_path else None
    raw_session = _text(getattr(args, "session_ref_evidence", None))
    session_path = _lane_session_ref_evidence_path(repo_root, raw_session, blockers) if raw_session else None
    session_evidence = _load_json_mapping(session_path, "session ref evidence", blockers) if session_path else None
    session_lifecycle = (
        _session_lifecycle_from_evidence(session_evidence, "session ref evidence", blockers, raw_evidence=raw_session)
        if session_evidence
        else None
    )

    admission_id = _text(getattr(args, "admission_id", None)) or "admitted-worker"
    if not _safe_id(admission_id):
        blockers.append("manege admit-worker needs safe --admission-id")
    max_changed_files = _positive_int(getattr(args, "max_changed_files", None)) or 100
    expected_launch_head_sha = _text(getattr(args, "expected_launch_head_sha", None))
    if expected_launch_head_sha and not SHA_RE.fullmatch(expected_launch_head_sha):
        blockers.append("--expected-launch-head-sha must be a 40-character SHA")
    expected_current_head_sha = _text(getattr(args, "expected_current_head_sha", None))
    if expected_current_head_sha and not SHA_RE.fullmatch(expected_current_head_sha):
        blockers.append("--expected-current-head-sha must be a 40-character SHA")

    confirm_admission = bool(getattr(args, "confirm_admission", False))
    dry_run = bool(getattr(args, "dry_run", False)) or not confirm_admission
    if confirm_admission and getattr(args, "dry_run", False):
        warnings.append("--dry-run was supplied with --confirm-admission; no run evidence will be written")

    worker_id = ""
    worker_status = ""
    worker_result = ""
    lane: dict[str, str] = {"id": "unknown", "task": "", "branch": ""}
    raw_manifest = ""
    manifest: dict[str, Any] | None = None
    worktree_root: Path | None = None
    evidence_dir = ""
    raw_launch = ""
    launch: dict[str, Any] | None = None
    launch_head_sha = ""
    worker_current_head_sha = ""
    current_head_sha = ""
    backend: dict[str, Any] = {}
    executor_profile: dict[str, Any] = {}
    private_output: dict[str, Any] = {}
    private_output_ref = ""
    output_sha256 = ""
    changed_files: list[str] = []
    evidence_changed_files: list[str] = []
    actual_changed_files: list[str] = []
    actual_evidence_files: list[str] = []
    out_of_scope_files: list[str] = []
    allowed_paths: list[str] = []
    rebase_evidence: dict[str, Any] | None = None

    if session_lifecycle:
        if session_lifecycle["state"] != "completed":
            blockers.append(
                f"session ref evidence state must be completed before worker admission (got {session_lifecycle['state']})"
            )

    if worker:
        if worker.get("kind") != "manege_runtime_worker_output_evidence":
            blockers.append("worker output evidence kind must be manege_runtime_worker_output_evidence")
        worker_status = _text(worker.get("status"))
        if worker_status != "worker_output_ready":
            blockers.append("worker output evidence status must be worker_output_ready before admission")
        worker_result = _text(worker.get("result"))
        if worker_result != "completed":
            blockers.append("worker output evidence result must be completed before admission")
        worker_id = _text(worker.get("worker_id"))
        if not _safe_id(worker_id):
            blockers.append("worker output evidence needs safe worker_id")

        worker_task = _text(worker.get("task"))
        if report["task"] and worker_task and report["task"] != worker_task:
            blockers.append("worker output evidence task must match --task")
        elif not report["task"] and worker_task:
            report["task"] = worker_task
        lane = _lane_from_run_evidence(worker, "worker output evidence", blockers)

        launch_head_sha = _text(worker.get("launch_head_sha")).lower()
        if not SHA_RE.fullmatch(launch_head_sha):
            blockers.append("worker output evidence launch_head_sha must be a 40-character SHA")
        if expected_launch_head_sha and launch_head_sha and expected_launch_head_sha.lower() != launch_head_sha:
            blockers.append("worker output evidence launch_head_sha must match --expected-launch-head-sha")
        worker_current_head_sha = _text(worker.get("current_head_sha")).lower()
        if not SHA_RE.fullmatch(worker_current_head_sha):
            blockers.append("worker output evidence current_head_sha must be a 40-character SHA")
        if expected_current_head_sha and worker_current_head_sha and expected_current_head_sha.lower() != worker_current_head_sha:
            blockers.append("worker output evidence current_head_sha must match --expected-current-head-sha")

        changed_files = _changed_files_from_evidence(worker.get("changed_files"), "worker output evidence", blockers)
        if len(changed_files) > max_changed_files:
            blockers.append(f"worker changed files exceed --max-changed-files: {len(changed_files)}")
        evidence_changed_files = _changed_files_from_evidence(
            worker.get("evidence_changed_files"),
            "worker output evidence evidence_changed_files",
            blockers,
        )
        out_of_scope_files = _changed_files_from_evidence(
            worker.get("out_of_scope_files"),
            "worker output evidence out_of_scope_files",
            blockers,
        )
        if out_of_scope_files:
            blockers.append(f"worker output evidence already reports out-of-scope files: {', '.join(out_of_scope_files)}")

        backend_value = worker.get("backend")
        if isinstance(backend_value, dict):
            backend = backend_value
            backend_key = _text(backend.get("key"))
            if backend_key not in MANEGE_RUNTIME_BACKENDS:
                blockers.append("worker output evidence backend.key must be supported")
            if _text(backend.get("runtime_policy")) != "external_private_runtime":
                blockers.append("worker output evidence backend.runtime_policy must be external_private_runtime")
        else:
            blockers.append("worker output evidence needs backend mapping")

        private_output_value = worker.get("private_output")
        if isinstance(private_output_value, dict):
            private_output = private_output_value
            private_output_ref = _private_ref(private_output.get("ref"), "worker private_output.ref", blockers, required=True)
            output_sha256 = _optional_sha256(private_output.get("sha256"), "worker private_output.sha256", blockers)
            if _text(private_output.get("role")) != "evidence":
                blockers.append("worker private_output.role must be evidence")
        else:
            blockers.append("worker output evidence needs private_output mapping")

        if session_lifecycle:
            if session_lifecycle["ref"] != private_output_ref:
                blockers.append("session ref evidence session ref must match worker private_output.ref")
            session_lane = session_lifecycle["lane"] if isinstance(session_lifecycle.get("lane"), dict) else {}
            if session_lane:
                if session_lane.get("id") != lane.get("id") or session_lane.get("branch") != lane.get("branch"):
                    blockers.append("session ref evidence lane must match worker output evidence lane")
            session_backend = session_lifecycle["backend"] if isinstance(session_lifecycle.get("backend"), dict) else {}
            if _text(session_backend.get("key")) and backend and _text(session_backend.get("key")) != _text(backend.get("key")):
                blockers.append("session ref evidence backend must match worker output evidence backend")

        authority = worker.get("worker_authority")
        if not isinstance(authority, dict):
            blockers.append("worker output evidence needs worker_authority mapping")
        else:
            if _text(authority.get("worker_output_role")) != "evidence":
                blockers.append("worker authority worker_output_role must be evidence")
            if _text(authority.get("merge_authority")) != "none":
                blockers.append("worker authority merge_authority must be none")
            if _text(authority.get("publish_authority")) != "none":
                blockers.append("worker authority publish_authority must be none")
            if authority.get("review_required_before_integration") is not True:
                blockers.append("worker authority must require review before integration")

        private_boundary = worker.get("private_boundary")
        if not isinstance(private_boundary, dict):
            blockers.append("worker output evidence needs private_boundary mapping")
        else:
            if private_boundary.get("committed_command_material") is not False:
                blockers.append("worker private_boundary.committed_command_material must be false")
            if _text(private_boundary.get("transcript")) != "private_ref_only":
                blockers.append("worker private_boundary.transcript must be private_ref_only")
            if _text(private_boundary.get("raw_worker_output")) != "not_committed":
                blockers.append("worker private_boundary.raw_worker_output must be not_committed")

        safety = worker.get("safety_boundary")
        if not isinstance(safety, dict):
            blockers.append("worker output evidence needs safety_boundary mapping")
        else:
            if safety.get("worker_output_evidence_written") is not True:
                blockers.append("worker output evidence must have safety_boundary.worker_output_evidence_written true")
            for key in (
                "speculoos_executor_spawned",
                "speculoos_host_session_spawned",
                "speculoos_shell_command_executed",
                "speculoos_provider_call_performed",
                "branch_pushed",
                "pull_request_opened",
                "merge_performed",
                "release_performed",
            ):
                if bool(safety.get(key)):
                    blockers.append(f"worker output evidence safety_boundary.{key} must be false before admission")

        executor_profile_value = worker.get("executor_profile")
        if isinstance(executor_profile_value, dict):
            executor_profile = executor_profile_value
        else:
            blockers.append("worker output evidence needs executor_profile mapping")

        raw_launch = _text(worker.get("launch_evidence"))
        if not raw_launch:
            blockers.append("worker output evidence needs launch_evidence path")
        else:
            launch_path = _lane_launch_evidence_path(repo_root, raw_launch, blockers)
            if launch_path:
                launch = _load_json_mapping(launch_path, "launch evidence", blockers)
        if session_lifecycle and session_lifecycle["launch_evidence"] and raw_launch and session_lifecycle["launch_evidence"] != raw_launch:
            blockers.append("session ref evidence launch_evidence must match worker output evidence")
        raw_manifest = _text(worker.get("manifest"))
        if not raw_manifest:
            blockers.append("worker output evidence needs manifest path")
        else:
            manifest_path = _lane_manifest_path(repo_root, raw_manifest, blockers)
            if manifest_path:
                manifest = _load_json_mapping(manifest_path, "lane manifest", blockers)
                worktree_root = _worktree_root_from_manifest_path(manifest_path, blockers)

    if launch:
        if launch.get("kind") != "manege_compagnon_launch_evidence":
            blockers.append("launch evidence kind must be manege_compagnon_launch_evidence")
        if _text(launch.get("status")) != "launch_ready":
            blockers.append("launch evidence status must still be launch_ready")
        launch_task = _text(launch.get("task"))
        if report["task"] and launch_task and report["task"] != launch_task:
            blockers.append("launch evidence task must match admitted worker task")
        launch_lane = _lane_from_run_evidence(launch, "launch evidence", blockers)
        if launch_lane["id"] != lane["id"] or launch_lane["branch"] != lane["branch"]:
            blockers.append("launch evidence lane must match worker output evidence lane")
        launch_recorded_head = _text(launch.get("head_sha")).lower()
        if launch_head_sha and launch_recorded_head and launch_recorded_head != launch_head_sha:
            blockers.append("launch evidence head_sha must match worker launch_head_sha")
        launch_policy = launch.get("launch_policy")
        if not isinstance(launch_policy, dict):
            blockers.append("launch evidence needs launch_policy mapping")
        else:
            if _text(launch_policy.get("runtime_backend")) != _text(backend.get("key")):
                blockers.append("launch evidence runtime_backend must match worker backend")
            if launch_policy.get("launch_authorized") is not True:
                blockers.append("launch evidence must still be launch-authorized")
            if _text(launch_policy.get("external_worker_output_expected")) != "private_ref_only":
                blockers.append("launch evidence must expect private-ref worker output")
        launch_request = launch.get("request")
        if isinstance(launch_request, dict):
            allowed_paths = _bounded_text_list(
                launch_request.get("allowed_paths"),
                "launch request allowed_paths",
                blockers,
                max_items=30,
                max_length=200,
            )
            for path in allowed_paths:
                _validate_relative_path(path, "launch request allowed_paths", blockers)
        else:
            blockers.append("launch evidence needs request mapping")

    if manifest:
        if manifest.get("kind") != "manege_lane_manifest":
            blockers.append("lane manifest kind must be manege_lane_manifest")
        manifest_lane = manifest.get("lane")
        if not isinstance(manifest_lane, dict):
            blockers.append("lane manifest needs lane mapping")
        else:
            manifest_lane_id = _text(manifest_lane.get("id"))
            manifest_lane_branch = _text(manifest_lane.get("branch"))
            if manifest_lane_id and manifest_lane_id != lane["id"]:
                blockers.append("lane manifest id must match worker evidence lane id")
            if manifest_lane_branch and manifest_lane_branch != lane["branch"]:
                blockers.append("lane manifest branch must match worker evidence lane branch")
        evidence_dir = _text(manifest.get("evidence_dir"))
        if not evidence_dir:
            blockers.append("lane manifest needs evidence_dir")
        else:
            _validate_relative_path(evidence_dir, "lane manifest evidence_dir", blockers)
        rebase_value = manifest.get("rebase")
        if isinstance(rebase_value, dict) and rebase_value.get("fresh_run_required") is True:
            rebase_evidence = {
                "evidence_file": _text(rebase_value.get("latest_evidence")) or None,
                "old_head_sha": _text(rebase_value.get("old_head_sha")) or None,
                "new_head_sha": _text(rebase_value.get("new_head_sha")) or None,
                "fresh_run_required": True,
                "fresh_exact_head_review_required": bool(rebase_value.get("fresh_exact_head_review_required")),
            }

    if worktree_root and not blockers:
        try:
            _git_output(worktree_root, "rev-parse", "--is-inside-work-tree")
            current_head_sha = _git_output(worktree_root, "rev-parse", "HEAD").lower()
            current_branch = _git_output(worktree_root, "branch", "--show-current")
        except subprocess.CalledProcessError:
            blockers.append("lane worktree HEAD is not resolvable for worker admission")
            current_branch = ""
        if current_branch and lane["branch"] and current_branch != lane["branch"]:
            blockers.append("lane worktree branch must match worker evidence lane branch before admission")
        if current_head_sha and worker_current_head_sha and current_head_sha != worker_current_head_sha:
            blockers.append("lane worktree HEAD must match worker evidence current_head_sha before admission")
        if expected_current_head_sha and current_head_sha and expected_current_head_sha.lower() != current_head_sha:
            blockers.append("lane worktree HEAD must match --expected-current-head-sha")
        if launch_head_sha:
            all_actual_changed = _changed_files_since_head(worktree_root, launch_head_sha, blockers)
            actual_evidence_files, actual_changed_files = _split_evidence_changed_files(all_actual_changed, evidence_dir)
            if len(actual_changed_files) > max_changed_files:
                blockers.append(f"actual worker changed files exceed --max-changed-files: {len(actual_changed_files)}")
            if actual_changed_files != changed_files:
                blockers.append("actual lane changed files must match worker output evidence changed_files before admission")
            out_of_scope_actual = _out_of_scope_files(actual_changed_files, allowed_paths)
            if out_of_scope_actual:
                blockers.append(f"actual lane changed files outside launch allowed paths: {', '.join(out_of_scope_actual)}")

    admitted_path = worker_path.with_name(f"run-{admission_id}.json") if worker_path else None
    admitted_display = _lane_admitted_worker_run_evidence_display(raw_worker, admission_id) if raw_worker else None
    admission_record = {
        "schema_version": "0.1",
        "kind": "manege_lane_run_evidence",
        "run_id": admission_id,
        "lane": lane,
        "manifest": raw_manifest or None,
        "status": "planned" if dry_run else "completed",
        "head_sha": current_head_sha or worker_current_head_sha or None,
        "rebase_evidence": rebase_evidence,
        "commands": [],
        "executor_profile": executor_profile,
        "changed_files": actual_changed_files or changed_files,
        "limits": {
            "max_changed_files": max_changed_files,
        },
        "created_at": datetime.now(UTC).replace(microsecond=0).isoformat(),
        "worker_admission": {
            "source_worker_output_evidence": raw_worker or None,
            "source_launch_evidence": raw_launch or None,
            "worker_id": worker_id or None,
            "worker_status": worker_status or None,
            "worker_result": worker_result or None,
            "backend": backend,
            "private_output": {
                "ref": private_output_ref or None,
                "sha256": output_sha256 or None,
                "summary": _bounded_text(private_output.get("summary"), "worker private_output.summary", blockers, max_length=240)
                if private_output
                else None,
                "role": "evidence",
            },
            "session_lifecycle": session_lifecycle,
            "recorded_changed_files": changed_files,
            "actual_changed_files": actual_changed_files,
            "recorded_evidence_changed_files": evidence_changed_files,
            "actual_evidence_changed_files": actual_evidence_files,
            "admission_policy": "private-ref-worker-output-reviewed-for-run-evidence",
        },
        "private_boundary": {
            "committed_command_material": False,
            "transcript": "private_ref_only",
            "raw_worker_output": "not_committed",
            "host_runtime_details": "operator_local_only",
        },
        "safety_boundary": {
            "worker_output_admitted": False,
            "executor_spawned": False,
            "host_session_spawned": False,
            "shell_command_executed": False,
            "branch_pushed": False,
            "pull_request_opened": False,
            "merge_performed": False,
            "release_performed": False,
            "provider_call_performed": False,
        },
    }
    if not blockers and not dry_run:
        assert admitted_path is not None
        admission_record["safety_boundary"]["worker_output_admitted"] = True
        admitted_path.parent.mkdir(parents=True, exist_ok=True)
        admitted_path.write_text(json.dumps(admission_record, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    checks.append(_check("manege_admit_worker_write_gate", "passed" if confirm_admission else "info", "--confirm-admission" if confirm_admission else "dry-run by default"))
    checks.append(_check("manege_admit_worker_private_ref", "passed" if private_output_ref.startswith("openclaw-private://") else "blocked", "private-ref-only"))
    checks.append(
        _check(
            "manege_admit_worker_session_lifecycle",
            "passed" if session_lifecycle and session_lifecycle.get("state") == "completed" else "info" if not raw_session else "blocked",
            _text(session_lifecycle.get("state")) if session_lifecycle else "not supplied",
        )
    )
    checks.append(_check("manege_admit_worker_changed_files", "blocked" if actual_changed_files and actual_changed_files != changed_files else "passed", str(len(changed_files))))
    checks.append(_check("manege_admit_worker_no_runtime_spawn", "passed", "admission writes run evidence only"))
    facts["manege_admit_worker_dry_run"] = "true" if dry_run else "false"
    facts["manege_admit_worker_changed_files"] = str(len(actual_changed_files or changed_files))
    facts["manege_admit_worker_result"] = worker_result or "missing"
    report.update(
        {
            "status": "blocked" if blockers else "planned" if dry_run else "admitted",
            "dry_run": dry_run,
            "worker_output_evidence": raw_worker or None,
            "admission_id": admission_id,
            "lane": lane,
            "manifest": raw_manifest or None,
            "worktree_path": str(worktree_root) if worktree_root else None,
            "launch_head_sha": launch_head_sha or None,
            "current_head_sha": current_head_sha or worker_current_head_sha or None,
            "private_output": admission_record["worker_admission"]["private_output"],
            "session_lifecycle": session_lifecycle,
            "changed_files": actual_changed_files or changed_files,
            "evidence_changed_files": actual_evidence_files or evidence_changed_files,
            "admitted_run_evidence_file": admitted_display,
            "worker_admission": admission_record["worker_admission"],
            "write_boundary": {
                "run_evidence_written": bool(not blockers and not dry_run),
                "executor_spawned": False,
                "host_session_spawned": False,
                "shell_command_executed": False,
                "branch_pushed": False,
                "pull_request_opened": False,
                "merge_performed": False,
                "release_performed": False,
                "external_calls": False,
                "provider_call_performed": False,
            },
        }
    )
    emit_report(report, bool(getattr(args, "json", False)))
    return 1 if blockers else 0


def _manege_gate(args: Namespace) -> int:
    report, facts, warnings, blockers, checks = _base_report(args, "manege gate")
    repo_root = Path(report["repo"])
    raw_evidence_paths = _list(getattr(args, "run_evidence", []))
    conflict_policy = _text(getattr(args, "conflict_policy", None)) or "stop-on-overlap"
    if conflict_policy not in MANEGE_CONFLICT_POLICIES:
        blockers.append("--conflict-policy must be supported")
    if not raw_evidence_paths:
        blockers.append("manege gate needs at least one --run-evidence")
    _block_duplicates(raw_evidence_paths, "run evidence", blockers)

    lanes: list[dict[str, Any]] = []
    for index, raw_evidence in enumerate(raw_evidence_paths, start=1):
        label = f"run evidence[{index}]"
        evidence_path = _lane_run_evidence_path(repo_root, raw_evidence, blockers)
        if evidence_path is None:
            continue
        evidence = _load_json_mapping(evidence_path, label, blockers)
        if evidence is None:
            continue
        if evidence.get("kind") != "manege_lane_run_evidence":
            blockers.append(f"{label} kind must be manege_lane_run_evidence")
        status = _text(evidence.get("status"))
        if status != "completed":
            blockers.append(f"{label} status must be completed before integration")
        lane = _lane_from_run_evidence(evidence, label, blockers)
        changed_files = _changed_files_from_evidence(evidence.get("changed_files"), label, blockers)
        lanes.append(
            {
                "lane": lane,
                "run_id": _text(evidence.get("run_id")) or None,
                "status": status or "unknown",
                "evidence_file": raw_evidence,
                "changed_files": changed_files,
                "changed_file_count": len(changed_files),
            }
        )

    _block_duplicates([lane["lane"]["id"] for lane in lanes], "lane id", blockers)
    overlaps = _lane_overlap_report(lanes)
    if overlaps and conflict_policy != "serialize":
        overlap_paths = ", ".join(item["path"] for item in overlaps[:5])
        blockers.append(f"changed-file overlap requires serialization or lane split: {overlap_paths}")
    elif overlaps:
        warnings.append("changed-file overlaps require serialized integration")

    changed_file_count = sum(lane["changed_file_count"] for lane in lanes)
    checks.append(_check("manege_gate_evidence_count", "passed" if lanes else "blocked", str(len(lanes))))
    checks.append(
        _check(
            "manege_gate_overlap_policy",
            "blocked" if overlaps and conflict_policy != "serialize" else "warning" if overlaps else "passed",
            f"{len(overlaps)} overlap(s); policy={conflict_policy}",
        )
    )
    checks.append(_check("manege_gate_write_boundary", "passed", "no worktree, executor, branch, PR, merge, release, provider, or ruleset writes"))

    integration_sequence = [
        {
            "position": index,
            "lane": lane["lane"]["id"],
            "branch": lane["lane"]["branch"],
            "evidence_file": lane["evidence_file"],
            "changed_file_count": lane["changed_file_count"],
        }
        for index, lane in enumerate(lanes, start=1)
    ]
    requires_serialization = bool(overlaps and conflict_policy == "serialize")
    status = "blocked" if blockers else "serialization_required" if requires_serialization else "ok"

    facts["manege_gate_lane_count"] = str(len(lanes))
    facts["manege_gate_changed_file_count"] = str(changed_file_count)
    facts["manege_gate_overlap_count"] = str(len(overlaps))
    facts["manege_conflict_policy"] = conflict_policy
    report.update(
        {
            "status": status,
            "conflict_policy": conflict_policy,
            "run_evidence": raw_evidence_paths,
            "lanes": lanes,
            "overlaps": overlaps,
            "integration_gate": {
                "can_integrate_without_serialization": not blockers and not overlaps,
                "requires_serialization": requires_serialization,
                "can_integrate_with_serialization": not blockers and (not overlaps or conflict_policy == "serialize"),
                "sequence": integration_sequence,
                "next_gate": "fresh validation and exact-head review for each accepted lane before merge",
            },
            "write_boundary": {
                "writes": False,
                "worktrees_created": False,
                "executor_spawned": False,
                "branch_pushed": False,
                "pull_request_opened": False,
                "merge_performed": False,
                "release_performed": False,
                "external_calls": False,
            },
        }
    )
    emit_report(report, bool(getattr(args, "json", False)))
    return 1 if blockers else 0


def _manege_sequence(args: Namespace) -> int:
    report, facts, warnings, blockers, checks = _base_report(args, "manege sequence")
    repo_root = Path(report["repo"])
    raw_evidence_paths = _list(getattr(args, "run_evidence", []))
    conflict_policy = _text(getattr(args, "conflict_policy", None)) or "serialize"
    base_branch = _text(getattr(args, "base", None)) or "dev"
    if conflict_policy not in MANEGE_CONFLICT_POLICIES:
        blockers.append("--conflict-policy must be supported")
    if not raw_evidence_paths:
        blockers.append("manege sequence needs at least one --run-evidence")
    _block_duplicates(raw_evidence_paths, "run evidence", blockers)

    current_base_head = ""
    try:
        current_base_head = _git_output(repo_root, "rev-parse", base_branch)
    except subprocess.CalledProcessError:
        blockers.append(f"base branch {base_branch!r} is not resolvable")

    lanes: list[dict[str, Any]] = []
    missing_local_branches: list[str] = []
    for index, raw_evidence in enumerate(raw_evidence_paths, start=1):
        label = f"run evidence[{index}]"
        evidence_path = _lane_run_evidence_path(repo_root, raw_evidence, blockers)
        if evidence_path is None:
            continue
        evidence = _load_json_mapping(evidence_path, label, blockers)
        if evidence is None:
            continue
        if evidence.get("kind") != "manege_lane_run_evidence":
            blockers.append(f"{label} kind must be manege_lane_run_evidence")
        status = _text(evidence.get("status"))
        if status != "completed":
            blockers.append(f"{label} status must be completed before sequencing")
        lane = _lane_from_run_evidence(evidence, label, blockers)
        changed_files = _changed_files_from_evidence(evidence.get("changed_files"), label, blockers)
        raw_manifest, manifest = _lane_manifest_from_run_evidence(repo_root, evidence, label, blockers)

        lane_base_branch = ""
        lane_base_head = ""
        if manifest:
            base_value = manifest.get("base")
            if not isinstance(base_value, dict):
                blockers.append(f"{label} lane manifest needs base mapping")
            else:
                lane_base_branch = _text(base_value.get("branch"))
                lane_base_head = _text(base_value.get("head_sha"))
                if lane_base_branch and lane_base_branch != base_branch:
                    blockers.append(f"{label} base branch must match --base")
                if lane_base_head and not re.fullmatch(r"[0-9a-f]{40}", lane_base_head):
                    blockers.append(f"{label} base head must be a 40-character SHA")

        branch_head = ""
        branch = lane["branch"]
        if branch:
            try:
                branch_head = _git_output(repo_root, "rev-parse", f"refs/heads/{branch}")
            except subprocess.CalledProcessError:
                missing_local_branches.append(branch)
                blockers.append(f"{label} local lane branch is missing: {branch}")
        else:
            blockers.append(f"{label} lane branch is required before sequencing")

        rebase_required = bool(current_base_head and lane_base_head and current_base_head != lane_base_head)
        lanes.append(
            {
                "lane": lane,
                "run_id": _text(evidence.get("run_id")) or None,
                "status": status or "unknown",
                "evidence_file": raw_evidence,
                "lane_manifest": raw_manifest or None,
                "base_branch": lane_base_branch or base_branch,
                "lane_base_head_sha": lane_base_head or None,
                "current_base_head_sha": current_base_head or None,
                "branch_head_sha": branch_head or None,
                "rebase_required": rebase_required,
                "changed_files": changed_files,
                "changed_file_count": len(changed_files),
            }
        )

    _block_duplicates([lane["lane"]["id"] for lane in lanes], "lane id", blockers)
    _block_duplicates([lane["lane"]["branch"] for lane in lanes if lane["lane"]["branch"]], "lane branch", blockers)
    overlaps = _lane_overlap_report(lanes)
    if overlaps and conflict_policy != "serialize":
        overlap_paths = ", ".join(item["path"] for item in overlaps[:5])
        blockers.append(f"changed-file overlap requires --conflict-policy serialize before sequencing: {overlap_paths}")
    elif overlaps:
        warnings.append("changed-file overlaps will be sequenced serially")

    rebase_required_count = sum(1 for lane in lanes if lane["rebase_required"])
    checks.append(_check("manege_sequence_evidence_count", "passed" if lanes else "blocked", str(len(lanes))))
    checks.append(_check("manege_sequence_base_ref", "passed" if current_base_head else "blocked", base_branch))
    checks.append(
        _check(
            "manege_sequence_local_branches",
            "blocked" if missing_local_branches else "passed",
            str(len(missing_local_branches)),
        )
    )
    checks.append(
        _check(
            "manege_sequence_overlap_policy",
            "blocked" if overlaps and conflict_policy != "serialize" else "warning" if overlaps else "passed",
            f"{len(overlaps)} overlap(s); policy={conflict_policy}",
        )
    )
    checks.append(_check("manege_sequence_write_boundary", "passed", "no rebase, branch update, PR, merge, release, provider, or ruleset writes"))

    sequence = [
        {
            "position": index,
            "lane": lane["lane"]["id"],
            "branch": lane["lane"]["branch"],
            "branch_head_sha": lane["branch_head_sha"],
            "base_branch": lane["base_branch"],
            "lane_base_head_sha": lane["lane_base_head_sha"],
            "current_base_head_sha": lane["current_base_head_sha"],
            "rebase_required": lane["rebase_required"],
            "run_evidence": lane["evidence_file"],
            "lane_manifest": lane["lane_manifest"],
            "changed_file_count": lane["changed_file_count"],
            "required_actions": _lane_sequence_actions(lane["rebase_required"]),
        }
        for index, lane in enumerate(lanes, start=1)
    ]
    status = "blocked" if blockers else "rebase_required" if rebase_required_count else "ready"
    facts["manege_sequence_lane_count"] = str(len(lanes))
    facts["manege_sequence_rebase_required_count"] = str(rebase_required_count)
    facts["manege_sequence_overlap_count"] = str(len(overlaps))
    facts["manege_conflict_policy"] = conflict_policy
    report.update(
        {
            "status": status,
            "conflict_policy": conflict_policy,
            "base_branch": base_branch,
            "current_base_head_sha": current_base_head or None,
            "run_evidence": raw_evidence_paths,
            "lanes": lanes,
            "overlaps": overlaps,
            "integration_sequence": sequence,
            "sequence_gate": {
                "ready_for_serial_integration": not blockers and rebase_required_count == 0,
                "rebase_required_before_integration": rebase_required_count > 0,
                "requires_serialization": bool(overlaps),
                "next_gate": "perform one lane at a time with fresh validation, exact-head review, and merge-plan evidence",
            },
            "write_boundary": {
                "writes": False,
                "worktrees_created": False,
                "executor_spawned": False,
                "rebase_performed": False,
                "branch_updated": False,
                "branch_pushed": False,
                "pull_request_opened": False,
                "merge_performed": False,
                "release_performed": False,
                "external_calls": False,
            },
        }
    )
    emit_report(report, bool(getattr(args, "json", False)))
    return 1 if blockers else 0


def _manege_report_lane(
    *,
    repo_root: Path,
    raw_evidence: str,
    label: str,
    expected_base: str,
    current_base_head: str,
    blockers: list[str],
) -> dict[str, Any] | None:
    evidence_path = _lane_run_evidence_path(repo_root, raw_evidence, blockers)
    if evidence_path is None:
        return None
    evidence = _load_json_mapping(evidence_path, label, blockers)
    if evidence is None:
        return None

    rejection_reasons: list[str] = []
    if evidence.get("kind") != "manege_lane_run_evidence":
        rejection_reasons.append(f"{label} kind must be manege_lane_run_evidence")
    run_status = _text(evidence.get("status")) or "unknown"
    if run_status != "completed":
        rejection_reasons.append(f"{label} status must be completed before integration")
    lane = _lane_from_run_evidence(evidence, label, rejection_reasons)
    changed_files = _changed_files_from_evidence(evidence.get("changed_files"), label, rejection_reasons)
    raw_manifest, manifest = _lane_manifest_from_run_evidence(repo_root, evidence, label, rejection_reasons)
    session_lifecycle: dict[str, Any] | None = None
    worker_admission = evidence.get("worker_admission")
    if isinstance(worker_admission, dict) and isinstance(worker_admission.get("session_lifecycle"), dict):
        lifecycle = worker_admission["session_lifecycle"]
        session_state = _text(lifecycle.get("state"))
        session_ref = _private_ref(
            lifecycle.get("ref"),
            f"{label} worker_admission.session_lifecycle.ref",
            rejection_reasons,
            required=True,
        )
        if session_state != "completed":
            rejection_reasons.append(f"{label} session lifecycle state must be completed before integration")
        session_lifecycle = {
            "source_session_ref_evidence": _text(lifecycle.get("source_session_ref_evidence")) or None,
            "session_id": _text(lifecycle.get("session_id")) or None,
            "state": session_state or None,
            "terminal": bool(lifecycle.get("terminal")),
            "ref": session_ref or None,
            "backend": lifecycle.get("backend") if isinstance(lifecycle.get("backend"), dict) else {},
            "command_profile": lifecycle.get("command_profile") if isinstance(lifecycle.get("command_profile"), dict) else {},
        }

    lane_base_branch = ""
    lane_base_head = ""
    if manifest:
        base_value = manifest.get("base")
        if not isinstance(base_value, dict):
            rejection_reasons.append(f"{label} lane manifest needs base mapping")
        else:
            lane_base_branch = _text(base_value.get("branch"))
            lane_base_head = _text(base_value.get("head_sha")).lower()
            if lane_base_branch and lane_base_branch != expected_base:
                rejection_reasons.append(f"{label} base branch must match --expected-base")
            if lane_base_head and not SHA_RE.fullmatch(lane_base_head):
                rejection_reasons.append(f"{label} base head must be a 40-character SHA")

    branch_head = ""
    branch = lane["branch"]
    if branch:
        try:
            branch_head = _git_output(repo_root, "rev-parse", f"refs/heads/{branch}").lower()
        except subprocess.CalledProcessError:
            rejection_reasons.append(f"{label} local lane branch is missing: {branch}")
    else:
        rejection_reasons.append(f"{label} lane branch is required before integration reporting")

    run_head_sha = _text(evidence.get("head_sha")).lower()
    if run_head_sha and not SHA_RE.fullmatch(run_head_sha):
        rejection_reasons.append(f"{label} run evidence head_sha must be a 40-character SHA when present")
    if branch_head and run_head_sha and branch_head != run_head_sha:
        rejection_reasons.append(f"{label} run evidence head_sha does not match local lane branch head")

    rebase_required = bool(current_base_head and lane_base_head and current_base_head != lane_base_head)
    if rebase_required:
        rejection_reasons.append(f"{label} lane base is stale and needs rebase before integration")

    rebase_lineage_required = False
    rebase_lineage_satisfied = True
    latest_rebase_evidence = ""
    latest_rebase_new_head = ""
    evidence_rebase_file = ""
    evidence_rebase_head = ""
    if manifest:
        latest_rebase = manifest.get("rebase")
        if isinstance(latest_rebase, dict) and latest_rebase.get("fresh_run_required") is True:
            rebase_lineage_required = True
            latest_rebase_evidence = _text(latest_rebase.get("latest_evidence"))
            latest_rebase_new_head = _text(latest_rebase.get("new_head_sha")).lower()
            evidence_rebase = evidence.get("rebase_evidence") if isinstance(evidence, dict) else None
            evidence_rebase_file = _text(evidence_rebase.get("evidence_file")) if isinstance(evidence_rebase, dict) else ""
            evidence_rebase_head = _text(evidence_rebase.get("new_head_sha")).lower() if isinstance(evidence_rebase, dict) else ""
            if not latest_rebase_evidence or evidence_rebase_file != latest_rebase_evidence:
                rebase_lineage_satisfied = False
                rejection_reasons.append(f"{label} run evidence was invalidated by lane rebase")
            if latest_rebase_new_head and evidence_rebase_head and evidence_rebase_head != latest_rebase_new_head:
                rebase_lineage_satisfied = False
                rejection_reasons.append(f"{label} run evidence rebase lineage does not match the latest lane rebase head")

    return {
        "lane": lane,
        "run_id": _text(evidence.get("run_id")) or None,
        "run_status": run_status,
        "evidence_file": raw_evidence,
        "lane_manifest": raw_manifest or None,
        "base_branch": lane_base_branch or expected_base,
        "lane_base_head_sha": lane_base_head or None,
        "current_base_head_sha": current_base_head or None,
        "branch_head_sha": branch_head or None,
        "run_head_sha": run_head_sha or None,
        "rebase_required": rebase_required,
        "rebase_lineage": {
            "required": rebase_lineage_required,
            "latest_rebase_evidence": latest_rebase_evidence or None,
            "latest_rebase_new_head_sha": latest_rebase_new_head or None,
            "run_rebase_evidence": evidence_rebase_file or None,
            "run_rebase_new_head_sha": evidence_rebase_head or None,
            "satisfied": rebase_lineage_satisfied,
        },
        "changed_files": changed_files,
        "changed_file_count": len(changed_files),
        "session_lifecycle": session_lifecycle,
        "rejection_reasons": rejection_reasons,
    }


def _manege_report_classification(lane: dict[str, Any]) -> str:
    reasons = " ".join(lane["rejection_reasons"])
    if not lane["rejection_reasons"]:
        return "accepted"
    if "overlap" in reasons:
        return "overlap_blocked"
    if "invalidated by lane rebase" in reasons or "rebase lineage" in reasons:
        return "invalidated"
    if lane["rebase_required"]:
        return "rebase_required"
    if lane["run_status"] != "completed":
        return "incomplete"
    return "rejected"


def _manege_report(args: Namespace) -> int:
    report, facts, warnings, blockers, checks = _base_report(args, "manege report")
    repo_root = Path(report["repo"])
    raw_evidence_paths = _list(getattr(args, "run_evidence", []))
    conflict_policy = _text(getattr(args, "conflict_policy", None)) or "serialize"
    expected_base = _text(getattr(args, "expected_base", None)) or _text(getattr(args, "base", None)) or "dev"
    if conflict_policy not in MANEGE_CONFLICT_POLICIES:
        blockers.append("--conflict-policy must be supported")
    if not raw_evidence_paths:
        blockers.append("manege report needs at least one --run-evidence")
    _block_duplicates(raw_evidence_paths, "run evidence", blockers)

    current_base_head = ""
    try:
        current_base_head = _git_output(repo_root, "rev-parse", expected_base).lower()
    except subprocess.CalledProcessError:
        blockers.append(f"base branch {expected_base!r} is not resolvable")

    lanes: list[dict[str, Any]] = []
    for index, raw_evidence in enumerate(raw_evidence_paths, start=1):
        lane_report = _manege_report_lane(
            repo_root=repo_root,
            raw_evidence=raw_evidence,
            label=f"run evidence[{index}]",
            expected_base=expected_base,
            current_base_head=current_base_head,
            blockers=blockers,
        )
        if lane_report is not None:
            lanes.append(lane_report)

    lane_id_counts: dict[str, int] = {}
    for lane in lanes:
        lane_id = lane["lane"]["id"]
        lane_id_counts[lane_id] = lane_id_counts.get(lane_id, 0) + 1
    duplicate_lane_ids = sorted(lane_id for lane_id, count in lane_id_counts.items() if count > 1)
    for lane in lanes:
        if lane["lane"]["id"] in duplicate_lane_ids:
            lane["rejection_reasons"].append(f"duplicate lane id in report: {lane['lane']['id']}")

    overlaps = _lane_overlap_report(lanes)
    if overlaps and conflict_policy != "serialize":
        for lane in lanes:
            lane_id = lane["lane"]["id"]
            lane_overlaps = [item["path"] for item in overlaps if lane_id in item["lanes"]]
            if lane_overlaps:
                lane["rejection_reasons"].append(
                    "changed-file overlap requires --conflict-policy serialize before integration: "
                    + ", ".join(lane_overlaps[:5])
                )
    elif overlaps:
        warnings.append("changed-file overlaps require serialized integration")

    for lane in lanes:
        lane["classification"] = _manege_report_classification(lane)
        lane["accepted"] = lane["classification"] == "accepted"
        lane["required_actions"] = _lane_sequence_actions(lane["rebase_required"])
        if lane["classification"] == "invalidated":
            lane["required_actions"] = [
                "rerun lane validation after latest rebase",
                "request fresh exact-head review for the new lane head",
                "rerun manege report or manege integrate with the fresh run evidence",
            ]
        elif lane["classification"] == "rebase_required":
            lane["required_actions"] = _lane_sequence_actions(True)
        elif lane["classification"] == "accepted":
            lane["required_actions"] = [
                "request or verify exact-head review for the lane head",
                "run manege integrate with matching --expected-head-sha",
                "refresh base head before the next accepted lane",
            ]

    accepted_lanes = [lane for lane in lanes if lane["accepted"]]
    rejected_lanes = [lane for lane in lanes if not lane["accepted"]]
    classification_counts: dict[str, int] = {}
    for lane in lanes:
        classification = lane["classification"]
        classification_counts[classification] = classification_counts.get(classification, 0) + 1

    checks.append(_check("manege_report_evidence_count", "passed" if lanes else "blocked", str(len(lanes))))
    checks.append(_check("manege_report_base_ref", "passed" if current_base_head else "blocked", expected_base))
    checks.append(
        _check(
            "manege_report_overlap_policy",
            "warning" if overlaps and conflict_policy == "serialize" else "blocked" if overlaps else "passed",
            f"{len(overlaps)} overlap(s); policy={conflict_policy}",
        )
    )
    checks.append(_check("manege_report_write_boundary", "passed", "read-only; no rebase, branch update, PR, merge, release, provider, or ruleset writes"))

    facts["manege_report_lane_count"] = str(len(lanes))
    facts["manege_report_accepted_lane_count"] = str(len(accepted_lanes))
    facts["manege_report_rejected_lane_count"] = str(len(rejected_lanes))
    facts["manege_report_overlap_count"] = str(len(overlaps))
    facts["manege_conflict_policy"] = conflict_policy

    if blockers:
        status = "blocked"
    elif rejected_lanes:
        status = "attention_required"
    elif overlaps:
        status = "serialization_required"
    else:
        status = "ready"
    report.update(
        {
            "status": status,
            "kind": "manege_integration_report",
            "conflict_policy": conflict_policy,
            "base_branch": expected_base,
            "current_base_head_sha": current_base_head or None,
            "run_evidence": raw_evidence_paths,
            "lanes": lanes,
            "overlaps": overlaps,
            "integration_report": {
                "accepted_lane_count": len(accepted_lanes),
                "rejected_lane_count": len(rejected_lanes),
                "classification_counts": classification_counts,
                "accepted_lanes": [lane["lane"]["id"] for lane in accepted_lanes],
                "rejected_lanes": [
                    {
                        "lane": lane["lane"]["id"],
                        "classification": lane["classification"],
                        "rejection_reasons": lane["rejection_reasons"],
                    }
                    for lane in rejected_lanes
                ],
                "requires_serialization": bool(overlaps),
                "next_gate": "accepted lanes still need exact-head review and manege integrate before merge",
            },
            "write_boundary": {
                "writes": False,
                "worktrees_created": False,
                "executor_spawned": False,
                "rebase_performed": False,
                "branch_updated": False,
                "branch_pushed": False,
                "pull_request_opened": False,
                "merge_performed": False,
                "release_performed": False,
                "external_calls": False,
            },
        }
    )
    emit_report(report, bool(getattr(args, "json", False)))
    return 1 if blockers else 0


def _lane_rebase_evidence_display(raw_manifest: str, rebase_id: str, lane_id: str) -> str:
    if "/.speculoos/" in raw_manifest:
        worktree_prefix = raw_manifest.split("/.speculoos/", 1)[0]
    else:
        worktree_prefix = "<lane-worktree>"
    return f"{worktree_prefix.rstrip('/')}/.speculoos/manege/{lane_id or '<lane>'}/evidence/rebase-{rebase_id}.json"


def _run_lane_rebase(worktree_root: Path, base_branch: str, max_output_bytes: int) -> dict[str, Any]:
    argv = ["git", "rebase", base_branch]
    result: dict[str, Any] = {
        "argv": argv,
        "status": "failed",
        "returncode": None,
        "stdout": "",
        "stderr": "",
        "abort": None,
    }
    completed = subprocess.run(
        ["git", "-C", str(worktree_root), *argv[1:]],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    result.update(
        {
            "returncode": completed.returncode,
            "stdout": _truncate(completed.stdout, max_output_bytes),
            "stderr": _truncate(completed.stderr, max_output_bytes),
            "status": "passed" if completed.returncode == 0 else "failed",
        }
    )
    if completed.returncode != 0:
        abort = subprocess.run(
            ["git", "-C", str(worktree_root), "rebase", "--abort"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        result["abort"] = {
            "argv": ["git", "rebase", "--abort"],
            "returncode": abort.returncode,
            "stdout": _truncate(abort.stdout, max_output_bytes),
            "stderr": _truncate(abort.stderr, max_output_bytes),
            "status": "passed" if abort.returncode == 0 else "failed",
        }
    return result


def _manege_rebase(args: Namespace) -> int:
    report, facts, warnings, blockers, checks = _base_report(args, "manege rebase")
    repo_root = Path(report["repo"])
    raw_evidence_paths = _list(getattr(args, "run_evidence", []))
    if len(raw_evidence_paths) != 1:
        blockers.append("manege rebase needs exactly one --run-evidence")
    raw_evidence = raw_evidence_paths[0] if raw_evidence_paths else ""

    rebase_id = _text(getattr(args, "rebase_id", None)) or "lane-rebase"
    if not _safe_id(rebase_id):
        blockers.append("manege rebase needs safe --rebase-id")
    expected_old_head_sha = _text(getattr(args, "expected_old_head_sha", None)).lower()
    if not SHA_RE.fullmatch(expected_old_head_sha):
        blockers.append("manege rebase needs --expected-old-head-sha as a 40-character SHA")
    expected_base = _text(getattr(args, "expected_base", None)) or _text(getattr(args, "base", None)) or "dev"
    max_output_bytes = _positive_int(getattr(args, "max_output_bytes", None)) or 12000
    confirm_rebase = bool(getattr(args, "confirm_rebase", False))
    dry_run = bool(getattr(args, "dry_run", False)) or not confirm_rebase
    if confirm_rebase and getattr(args, "dry_run", False):
        warnings.append("--dry-run was supplied with --confirm-rebase; no rebase will be performed")

    evidence: dict[str, Any] | None = None
    lane: dict[str, str] = {"id": "unknown", "task": "", "branch": ""}
    raw_manifest = ""
    manifest: dict[str, Any] | None = None
    manifest_path: Path | None = None
    worktree_root: Path | None = None
    if raw_evidence:
        evidence_path = _lane_run_evidence_path(repo_root, raw_evidence, blockers)
        if evidence_path is not None:
            evidence = _load_json_mapping(evidence_path, "run evidence", blockers)
    if evidence is not None:
        if evidence.get("kind") != "manege_lane_run_evidence":
            blockers.append("run evidence kind must be manege_lane_run_evidence")
        if _text(evidence.get("status")) != "completed":
            blockers.append("run evidence status must be completed before rebase")
        lane = _lane_from_run_evidence(evidence, "run evidence", blockers)
        raw_manifest, manifest = _lane_manifest_from_run_evidence(repo_root, evidence, "run evidence", blockers)
        if raw_manifest:
            manifest_path = _lane_manifest_path(repo_root, raw_manifest, blockers)
            if manifest_path is not None:
                worktree_root = _worktree_root_from_manifest_path(manifest_path, blockers)

    lane_base_branch = ""
    lane_base_head = ""
    evidence_dir = ""
    if manifest:
        base_value = manifest.get("base")
        if not isinstance(base_value, dict):
            blockers.append("lane manifest needs base mapping")
        else:
            lane_base_branch = _text(base_value.get("branch"))
            lane_base_head = _text(base_value.get("head_sha"))
            if lane_base_branch and lane_base_branch != expected_base:
                blockers.append("lane manifest base branch must match --expected-base")
            if lane_base_head and not SHA_RE.fullmatch(lane_base_head):
                blockers.append("lane manifest base head must be a 40-character SHA")
        evidence_dir = _text(manifest.get("evidence_dir"))
        if not evidence_dir:
            blockers.append("lane manifest needs evidence_dir")
        else:
            _validate_relative_path(evidence_dir, "lane manifest evidence_dir", blockers)

    current_base_head = ""
    try:
        current_base_head = _git_output(repo_root, "rev-parse", expected_base)
    except subprocess.CalledProcessError:
        blockers.append(f"base branch {expected_base!r} is not resolvable")

    current_branch = ""
    branch_head = ""
    changed_files_before: list[str] = []
    evidence_changed_files: list[str] = []
    payload_changed_files: list[str] = []
    if worktree_root:
        try:
            _git_output(worktree_root, "rev-parse", "--is-inside-work-tree")
            current_branch = _git_output(worktree_root, "branch", "--show-current")
            branch_head = _git_output(worktree_root, "rev-parse", "HEAD")
            changed_files_before = _changed_files(worktree_root)
            evidence_changed_files, payload_changed_files = _split_evidence_changed_files(changed_files_before, evidence_dir)
        except subprocess.CalledProcessError:
            blockers.append("lane worktree is not a git worktree")
    if lane["branch"]:
        if current_branch and current_branch != lane["branch"]:
            blockers.append("lane worktree current branch must match run evidence lane branch")
    else:
        blockers.append("run evidence lane branch is required before rebase")
    if branch_head and expected_old_head_sha and branch_head.lower() != expected_old_head_sha:
        blockers.append("lane worktree HEAD does not match --expected-old-head-sha")
    if payload_changed_files:
        blockers.append("lane worktree has non-evidence changes; commit or discard payload changes before rebase")

    rebase_required = bool(current_base_head and lane_base_head and current_base_head != lane_base_head)
    evidence_display = _lane_rebase_evidence_display(raw_manifest, rebase_id, lane["id"]) if raw_manifest else None
    rebase_evidence_path = worktree_root / evidence_dir / f"rebase-{rebase_id}.json" if worktree_root and evidence_dir else None
    command_result: dict[str, Any] | None = None
    new_head_sha = branch_head
    changed_files_after: list[str] = []

    checks.append(_check("manege_rebase_evidence_count", "passed" if raw_evidence_paths else "blocked", str(len(raw_evidence_paths))))
    checks.append(_check("manege_rebase_base_ref", "passed" if current_base_head else "blocked", expected_base))
    checks.append(_check("manege_rebase_lane_branch", "passed" if branch_head else "blocked", lane["branch"] or "missing"))
    checks.append(
        _check(
            "manege_rebase_exact_old_head",
            "passed" if branch_head and expected_old_head_sha and branch_head.lower() == expected_old_head_sha else "blocked",
            expected_old_head_sha or "missing",
        )
    )
    checks.append(
        _check(
            "manege_rebase_dirty_payload_gate",
            "blocked" if payload_changed_files else "passed",
            str(len(payload_changed_files)),
        )
    )
    checks.append(
        _check(
            "manege_rebase_stale_base",
            "passed" if rebase_required else "info",
            "rebase required" if rebase_required else "base already fresh",
        )
    )
    checks.append(_check("manege_rebase_write_gate", "passed" if confirm_rebase else "info", "--confirm-rebase" if confirm_rebase else "dry-run by default"))

    if not blockers and not dry_run and rebase_required and worktree_root:
        command_result = _run_lane_rebase(worktree_root, expected_base, max_output_bytes)
        try:
            new_head_sha = _git_output(worktree_root, "rev-parse", "HEAD")
            changed_files_after = _changed_files(worktree_root)
        except subprocess.CalledProcessError:
            blockers.append("lane worktree HEAD is not resolvable after rebase")
        if command_result["status"] != "passed":
            blockers.append("lane rebase command failed; conflict resolution remains manual")

        branch_updated = command_result["status"] == "passed" and bool(branch_head and new_head_sha and branch_head != new_head_sha)
        invalidated_evidence = {
            "run_evidence": raw_evidence,
            "review_evidence": "invalidated" if branch_updated else "unchanged",
            "merge_plan": "invalidated" if branch_updated else "unchanged",
            "fresh_run_required": branch_updated,
            "fresh_exact_head_review_required": branch_updated,
            "reason": "lane rebase changed the exact head" if branch_updated else "lane head unchanged",
        }
        evidence_payload = {
            "schema_version": "0.1",
            "kind": "manege_lane_rebase_evidence",
            "rebase_id": rebase_id,
            "lane": lane,
            "manifest": raw_manifest,
            "source_run_evidence": raw_evidence,
            "status": "blocked" if blockers else "completed",
            "base": {
                "branch": expected_base,
                "recorded_head_sha": lane_base_head or None,
                "current_head_sha": current_base_head or None,
            },
            "head": {
                "old_sha": branch_head or None,
                "new_sha": new_head_sha or None,
                "changed": branch_updated,
            },
            "command": command_result,
            "changed_files_before": changed_files_before,
            "changed_files_after": changed_files_after,
            "invalidated_evidence": invalidated_evidence,
            "safety_boundary": {
                "rebase_performed": command_result["status"] == "passed",
                "branch_updated": branch_updated,
                "branch_pushed": False,
                "pull_request_opened": False,
                "merge_performed": False,
                "release_performed": False,
                "provider_call_performed": False,
            },
        }
        if rebase_evidence_path is not None:
            rebase_evidence_path.parent.mkdir(parents=True, exist_ok=True)
            rebase_evidence_path.write_text(json.dumps(evidence_payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        if not blockers and branch_updated and manifest_path is not None and manifest is not None:
            manifest["base"] = {"branch": expected_base, "head_sha": current_base_head}
            manifest["status"] = "rebased"
            manifest["executor_status"] = "invalidated_by_rebase"
            manifest["rebase"] = {
                "latest_evidence": evidence_display,
                "source_run_evidence": raw_evidence,
                "old_base_head_sha": lane_base_head or None,
                "new_base_head_sha": current_base_head or None,
                "old_head_sha": branch_head or None,
                "new_head_sha": new_head_sha or None,
                "fresh_run_required": True,
                "fresh_exact_head_review_required": True,
                "rebased_at": datetime.now(UTC).replace(microsecond=0).isoformat(),
            }
            manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    elif not blockers and not dry_run and not rebase_required:
        warnings.append("lane base already matches current base; no rebase was performed")

    branch_updated = bool(command_result and command_result.get("status") == "passed" and branch_head and new_head_sha and branch_head != new_head_sha)
    rebase_performed = bool(command_result and command_result.get("status") == "passed")
    evidence_written = bool(command_result and rebase_evidence_path is not None)
    facts["manege_rebase_lane"] = lane["id"]
    facts["manege_rebase_expected_base"] = expected_base
    facts["manege_rebase_rebase_required"] = "true" if rebase_required else "false"
    facts["manege_rebase_dry_run"] = "true" if dry_run else "false"
    facts["manege_rebase_old_head_sha"] = branch_head or "missing"
    facts["manege_rebase_new_head_sha"] = new_head_sha or "missing"
    status = "blocked" if blockers else "planned" if dry_run and rebase_required else "fresh" if not rebase_required else "rebased"
    report.update(
        {
            "status": status,
            "dry_run": dry_run,
            "lane": lane,
            "run_evidence": raw_evidence or None,
            "lane_manifest": raw_manifest or None,
            "worktree_path": str(worktree_root) if worktree_root else None,
            "base_branch": expected_base,
            "lane_base_head_sha": lane_base_head or None,
            "current_base_head_sha": current_base_head or None,
            "old_head_sha": branch_head or None,
            "new_head_sha": new_head_sha or None,
            "rebase_required": rebase_required,
            "rebase_evidence_file": evidence_display,
            "command_result": command_result,
            "changed_files_before": changed_files_before,
            "evidence_changed_files": evidence_changed_files,
            "payload_changed_files": payload_changed_files,
            "changed_files_after": changed_files_after,
            "invalidated_evidence": {
                "run_evidence": raw_evidence or None,
                "fresh_run_required": branch_updated,
                "fresh_exact_head_review_required": branch_updated,
                "reason": "lane rebase changed the exact head" if branch_updated else "no branch head change recorded",
            },
            "write_boundary": {
                "writes": evidence_written or branch_updated,
                "evidence_written": evidence_written,
                "rebase_performed": rebase_performed,
                "branch_updated": branch_updated,
                "branch_pushed": False,
                "pull_request_opened": False,
                "merge_performed": False,
                "release_performed": False,
                "external_calls": False,
            },
        }
    )
    emit_report(report, bool(getattr(args, "json", False)))
    return 1 if blockers else 0


def _lane_merge_namespace(
    args: Namespace,
    *,
    pr_number: str,
    expected_base: str,
    expected_head_branch: str,
    expected_head_sha: str,
    evidence_file: str | None = None,
) -> Namespace:
    return Namespace(
        repo=getattr(args, "repo", "."),
        base=getattr(args, "base", "dev"),
        repo_slug=getattr(args, "repo_slug", None),
        pr=pr_number,
        expected_base=expected_base,
        expected_head_branch=expected_head_branch,
        expected_head_sha=expected_head_sha,
        actor=_text(getattr(args, "actor", None)) or "mergeguez_dev_merge",
        merge_method=_text(getattr(args, "merge_method", None)) or "merge",
        delete_branch=bool(getattr(args, "delete_branch", False)),
        live_check=True,
        broker_command=getattr(args, "broker_command", None) or "mergeguez",
        broker_repo=getattr(args, "broker_repo", None),
        broker_with_project_token=bool(getattr(args, "broker_with_project_token", False)),
        self_review_artifact=getattr(args, "self_review_artifact", []),
        expected_actor_login=getattr(args, "expected_actor_login", None),
        confirm_auto_merge=bool(getattr(args, "confirm_merge", False)),
        confirm_branch_cleanup=bool(getattr(args, "confirm_branch_cleanup", False)),
        evidence_file=evidence_file,
        json=True,
    )


def _manege_integrate(args: Namespace) -> int:
    report, facts, warnings, blockers, checks = _base_report(args, "manege integrate")
    repo_root = Path(report["repo"])
    raw_evidence_paths = _list(getattr(args, "run_evidence", []))
    if len(raw_evidence_paths) != 1:
        blockers.append("manege integrate needs exactly one --run-evidence")
    raw_evidence = raw_evidence_paths[0] if raw_evidence_paths else ""

    pr_number = _text(getattr(args, "pr", None)).removeprefix("#")
    if not pr_number or not pr_number.isdigit() or int(pr_number) <= 0:
        blockers.append("manege integrate needs --pr as a positive integer")
    expected_head_sha = _text(getattr(args, "expected_head_sha", None)).lower()
    if not SHA_RE.fullmatch(expected_head_sha):
        blockers.append("manege integrate needs --expected-head-sha as a 40-character SHA")
    expected_base = _text(getattr(args, "expected_base", None)) or _text(getattr(args, "base", None)) or "dev"
    actor = _text(getattr(args, "actor", None)) or "mergeguez_dev_merge"
    evidence_dir = _text(getattr(args, "evidence_dir", None)) or "tmp/speculoos/manege-integration"
    _validate_relative_path(evidence_dir, "--evidence-dir", blockers)
    evidence_dir = evidence_dir.rstrip("/")
    confirm_merge = bool(getattr(args, "confirm_merge", False))
    confirm_cleanup = bool(getattr(args, "confirm_branch_cleanup", False))
    dry_run = bool(getattr(args, "dry_run", False)) or not confirm_merge
    if confirm_merge and getattr(args, "dry_run", False):
        warnings.append("--dry-run was supplied with --confirm-merge; no broker merge will be performed")
    if confirm_cleanup and not confirm_merge:
        blockers.append("--confirm-branch-cleanup requires --confirm-merge in manege integrate")

    evidence: dict[str, Any] | None = None
    lane: dict[str, str] = {"id": "unknown", "task": "", "branch": ""}
    changed_files: list[str] = []
    raw_manifest = ""
    manifest: dict[str, Any] | None = None
    run_head_sha = ""
    if raw_evidence:
        evidence_path = _lane_run_evidence_path(repo_root, raw_evidence, blockers)
        if evidence_path is not None:
            evidence = _load_json_mapping(evidence_path, "run evidence", blockers)
    if evidence is not None:
        if evidence.get("kind") != "manege_lane_run_evidence":
            blockers.append("run evidence kind must be manege_lane_run_evidence")
        status = _text(evidence.get("status"))
        if status != "completed":
            blockers.append("run evidence status must be completed before integration")
        lane = _lane_from_run_evidence(evidence, "run evidence", blockers)
        changed_files = _changed_files_from_evidence(evidence.get("changed_files"), "run evidence", blockers)
        run_head_sha = _text(evidence.get("head_sha")).lower()
        if run_head_sha and not SHA_RE.fullmatch(run_head_sha):
            blockers.append("run evidence head_sha must be a 40-character SHA when present")
        raw_manifest, manifest = _lane_manifest_from_run_evidence(repo_root, evidence, "run evidence", blockers)

    lane_base_branch = ""
    lane_base_head = ""
    if manifest:
        base_value = manifest.get("base")
        if not isinstance(base_value, dict):
            blockers.append("lane manifest needs base mapping")
        else:
            lane_base_branch = _text(base_value.get("branch"))
            lane_base_head = _text(base_value.get("head_sha"))
            if lane_base_branch and lane_base_branch != expected_base:
                blockers.append("lane manifest base branch must match --expected-base")
            if lane_base_head and not SHA_RE.fullmatch(lane_base_head):
                blockers.append("lane manifest base head must be a 40-character SHA")

    current_base_head = ""
    try:
        current_base_head = _git_output(repo_root, "rev-parse", expected_base)
    except subprocess.CalledProcessError:
        blockers.append(f"base branch {expected_base!r} is not resolvable")

    expected_head_branch = _text(getattr(args, "expected_head_branch", None)) or lane["branch"]
    if not expected_head_branch:
        blockers.append("manege integrate needs --expected-head-branch or a lane branch")
    elif not _safe_branch(expected_head_branch):
        blockers.append("manege integrate expected head branch must be branch-like")
    elif lane["branch"] and expected_head_branch != lane["branch"]:
        blockers.append("expected head branch must match the lane branch")

    branch_head = ""
    if lane["branch"]:
        try:
            branch_head = _git_output(repo_root, "rev-parse", f"refs/heads/{lane['branch']}")
        except subprocess.CalledProcessError:
            blockers.append(f"local lane branch is missing: {lane['branch']}")
    if branch_head and expected_head_sha and branch_head.lower() != expected_head_sha:
        blockers.append("local lane branch head does not match --expected-head-sha")
    if run_head_sha and expected_head_sha and run_head_sha != expected_head_sha:
        blockers.append("run evidence head_sha does not match --expected-head-sha")

    rebase_lineage_ok = True
    latest_rebase_evidence = ""
    latest_rebase_new_head = ""
    if manifest:
        latest_rebase = manifest.get("rebase")
        if isinstance(latest_rebase, dict) and latest_rebase.get("fresh_run_required") is True:
            latest_rebase_evidence = _text(latest_rebase.get("latest_evidence"))
            latest_rebase_new_head = _text(latest_rebase.get("new_head_sha")).lower()
            evidence_rebase = evidence.get("rebase_evidence") if isinstance(evidence, dict) else None
            evidence_rebase_file = _text(evidence_rebase.get("evidence_file")) if isinstance(evidence_rebase, dict) else ""
            evidence_rebase_head = _text(evidence_rebase.get("new_head_sha")).lower() if isinstance(evidence_rebase, dict) else ""
            if not latest_rebase_evidence or evidence_rebase_file != latest_rebase_evidence:
                rebase_lineage_ok = False
                blockers.append("run evidence was invalidated by lane rebase; rerun lane validation after rebase")
            if latest_rebase_new_head and evidence_rebase_head and evidence_rebase_head != latest_rebase_new_head:
                rebase_lineage_ok = False
                blockers.append("run evidence rebase lineage does not match the latest lane rebase head")

    rebase_required = bool(current_base_head and lane_base_head and current_base_head != lane_base_head)
    if rebase_required:
        blockers.append("lane base is stale; rebase and rerun lane validation/review before merge execution")

    merge_evidence_file = f"{evidence_dir}/pr-{pr_number or 'unknown'}-{lane['id']}-merge.json"
    cleanup_evidence_file = f"{evidence_dir}/pr-{pr_number or 'unknown'}-{lane['id']}-branch-cleanup.json"
    checks.append(_check("manege_integrate_evidence_count", "passed" if raw_evidence_paths else "blocked", str(len(raw_evidence_paths))))
    checks.append(_check("manege_integrate_base_ref", "passed" if current_base_head else "blocked", expected_base))
    checks.append(_check("manege_integrate_lane_branch", "passed" if branch_head else "blocked", lane["branch"] or "missing"))
    checks.append(
        _check(
            "manege_integrate_exact_head",
            "passed" if branch_head and expected_head_sha and branch_head.lower() == expected_head_sha else "blocked",
            expected_head_sha or "missing",
        )
    )
    checks.append(
        _check(
            "manege_integrate_rebase_gate",
            "blocked" if rebase_required else "passed",
            "rebase required" if rebase_required else "base fresh",
        )
    )
    checks.append(
        _check(
            "manege_integrate_rebase_lineage",
            "blocked" if not rebase_lineage_ok else "passed",
            latest_rebase_evidence or "no rebase lineage required",
        )
    )
    checks.append(_check("manege_integrate_write_gate", "passed" if confirm_merge else "info", "--confirm-merge" if confirm_merge else "dry-run by default"))

    merge_plan: dict[str, Any] = {}
    merge_report: dict[str, Any] = {}
    cleanup_report: dict[str, Any] = {}
    merge_args = _lane_merge_namespace(
        args,
        pr_number=pr_number,
        expected_base=expected_base,
        expected_head_branch=expected_head_branch,
        expected_head_sha=expected_head_sha,
    )
    if not blockers:
        merge_plan = collect_merge_plan(merge_args)
        plan_blockers = list(merge_plan.get("blockers", []))
        if plan_blockers:
            blockers.extend(f"merge-plan: {item}" for item in plan_blockers)
        auto_merge = merge_plan.get("auto_merge") if isinstance(merge_plan.get("auto_merge"), dict) else {}
        if auto_merge.get("eligible") is not True:
            blockers.append("merge-plan auto_merge is not eligible for this lane")
        checks.append(
            _check(
                "manege_integrate_merge_plan",
                "blocked" if plan_blockers or auto_merge.get("eligible") is not True else "passed",
                _text(merge_plan.get("status")) or "unknown",
            )
        )

    if not blockers and not dry_run:
        merge_args = _lane_merge_namespace(
            args,
            pr_number=pr_number,
            expected_base=expected_base,
            expected_head_branch=expected_head_branch,
            expected_head_sha=expected_head_sha,
            evidence_file=merge_evidence_file,
        )
        merge_report = collect_auto_merge_execute(merge_args)
        if merge_report.get("status") != "merged":
            blockers.append("auto-merge execution did not report merged")
        if confirm_cleanup and not blockers:
            cleanup_args = _lane_merge_namespace(
                args,
                pr_number=pr_number,
                expected_base=expected_base,
                expected_head_branch=expected_head_branch,
                expected_head_sha=expected_head_sha,
                evidence_file=cleanup_evidence_file,
            )
            cleanup_report = collect_branch_cleanup_execute(cleanup_args)
            if cleanup_report.get("status") not in {"deleted", "cleaned"}:
                blockers.append("branch cleanup execution did not report deleted or cleaned")

    facts["manege_integrate_lane"] = lane["id"]
    facts["manege_integrate_pr"] = pr_number or "missing"
    facts["manege_integrate_expected_base"] = expected_base
    facts["manege_integrate_expected_head_branch"] = expected_head_branch or "missing"
    facts["manege_integrate_expected_head_sha"] = expected_head_sha or "missing"
    facts["manege_integrate_rebase_required"] = "true" if rebase_required else "false"
    facts["manege_integrate_dry_run"] = "true" if dry_run else "false"

    merge_performed = merge_report.get("status") == "merged"
    cleanup_performed = cleanup_report.get("status") in {"deleted", "cleaned"}
    status = "blocked" if blockers else "ready" if dry_run else "integrated" if cleanup_performed else "merged"
    report.update(
        {
            "status": status,
            "dry_run": dry_run,
            "lane": lane,
            "run_evidence": raw_evidence or None,
            "lane_manifest": raw_manifest or None,
            "changed_files": changed_files,
            "changed_file_count": len(changed_files),
            "base_branch": expected_base,
            "run_head_sha": run_head_sha or None,
            "lane_base_head_sha": lane_base_head or None,
            "current_base_head_sha": current_base_head or None,
            "branch_head_sha": branch_head or None,
            "rebase_required": rebase_required,
            "rebase_lineage": {
                "required": bool(latest_rebase_evidence),
                "latest_rebase_evidence": latest_rebase_evidence or None,
                "latest_rebase_new_head_sha": latest_rebase_new_head or None,
                "satisfied": rebase_lineage_ok,
            },
            "integration_execution": {
                "pr": pr_number or None,
                "expected_head_branch": expected_head_branch or None,
                "expected_head_sha": expected_head_sha or None,
                "actor": actor,
                "merge_method": _text(getattr(args, "merge_method", None)) or "merge",
                "delete_branch_after_merge": bool(getattr(args, "delete_branch", False)),
                "merge_evidence_file": merge_evidence_file,
                "branch_cleanup_evidence_file": cleanup_evidence_file if confirm_cleanup else None,
                "required_actions": _lane_sequence_actions(rebase_required),
            },
            "merge_plan": merge_plan,
            "merge_execution": merge_report,
            "branch_cleanup_execution": cleanup_report,
            "write_boundary": {
                "writes": merge_performed or cleanup_performed,
                "rebase_performed": False,
                "branch_updated": False,
                "branch_pushed": False,
                "pull_request_opened": False,
                "merge_performed": merge_performed,
                "branch_cleanup_performed": cleanup_performed,
                "release_performed": False,
                "provider_call_performed": False,
                "broker_write_performed": merge_performed or cleanup_performed,
            },
        }
    )
    emit_report(report, bool(getattr(args, "json", False)))
    return 1 if blockers else 0


def _manege_status(args: Namespace) -> int:
    report, facts, _warnings, blockers, checks = _base_report(args, "manege status")
    repo_root = Path(report["repo"])
    raw_manifests = _list(getattr(args, "lane_manifest", []))
    if not raw_manifests:
        blockers.append("manege status needs at least one --lane-manifest")
    _block_duplicates(raw_manifests, "lane manifest", blockers)

    lanes: list[dict[str, Any]] = []
    for index, raw_manifest in enumerate(raw_manifests, start=1):
        lane_status = _lane_status_from_manifest(repo_root, raw_manifest, f"lane manifest[{index}]", blockers)
        if lane_status is not None:
            lanes.append(lane_status)

    lane_status_counts: dict[str, int] = {}
    for lane in lanes:
        lane_status_counts[lane["status"]] = lane_status_counts.get(lane["status"], 0) + 1

    checks.append(_check("manege_status_lane_count", "passed" if lanes else "blocked", str(len(lanes))))
    checks.append(_check("manege_status_write_boundary", "passed", "read-only; no worktree, branch, PR, merge, release, provider, or ruleset writes"))
    facts["manege_status_lane_count"] = str(len(lanes))
    facts["manege_status_dirty_lane_count"] = str(lane_status_counts.get("dirty", 0))
    report.update(
        {
            "status": "blocked" if blockers else "ok",
            "lanes": lanes,
            "lane_status_counts": lane_status_counts,
            "write_boundary": {
                "writes": False,
                "worktrees_removed": False,
                "local_branch_deleted": False,
                "branch_pushed": False,
                "pull_request_opened": False,
                "merge_performed": False,
                "release_performed": False,
                "external_calls": False,
            },
        }
    )
    emit_report(report, bool(getattr(args, "json", False)))
    return 1 if blockers else 0


def _manege_teardown(args: Namespace) -> int:
    report, facts, warnings, blockers, checks = _base_report(args, "manege teardown")
    repo_root = Path(report["repo"])
    raw_manifests = _list(getattr(args, "lane_manifest", []))
    if not raw_manifests:
        blockers.append("manege teardown needs at least one --lane-manifest")
    _block_duplicates(raw_manifests, "lane manifest", blockers)
    confirm_teardown = bool(getattr(args, "confirm_teardown", False))
    dry_run = bool(getattr(args, "dry_run", False)) or not confirm_teardown
    allow_dirty_worktree = bool(getattr(args, "allow_dirty_worktree", False))
    if confirm_teardown and getattr(args, "dry_run", False):
        warnings.append("--dry-run was supplied with --confirm-teardown; no worktrees will be removed")

    lanes: list[dict[str, Any]] = []
    for index, raw_manifest in enumerate(raw_manifests, start=1):
        lane_status = _lane_status_from_manifest(repo_root, raw_manifest, f"lane manifest[{index}]", blockers)
        if lane_status is not None:
            lanes.append(lane_status)

    planned_teardowns: list[dict[str, Any]] = []
    for lane in lanes:
        if lane["status"] == "missing":
            action = "already_absent"
        elif lane["status"] in {"not_git_worktree"}:
            action = "blocked"
            blockers.append(f"lane {lane['lane']['id']} worktree is not a git worktree")
        elif lane["payload_changed_files"] and not allow_dirty_worktree:
            action = "blocked"
            blockers.append(f"lane {lane['lane']['id']} has non-evidence changes")
        else:
            action = "remove_worktree"
        planned_teardowns.append(
            {
                "lane": lane["lane"]["id"],
                "worktree_path": lane["worktree_path"],
                "status": lane["status"],
                "action": action,
                "force_required": bool(lane["changed_files"]),
                "payload_changed_files": lane["payload_changed_files"],
                "evidence_files": lane["evidence_files"],
            }
        )

    checks.append(_check("manege_teardown_write_gate", "passed" if confirm_teardown else "info", "--confirm-teardown" if confirm_teardown else "dry-run by default"))
    checks.append(_check("manege_teardown_lane_count", "passed" if lanes else "blocked", str(len(lanes))))

    removed_worktrees: list[dict[str, Any]] = []
    if not blockers and not dry_run:
        for lane, teardown in zip(lanes, planned_teardowns, strict=True):
            if teardown["action"] == "already_absent":
                removed_worktrees.append({**teardown, "removed": False})
                continue
            force = bool(lane["changed_files"])
            command = ["git", "-C", str(repo_root), "worktree", "remove"]
            if force:
                command.append("--force")
            command.append(lane["worktree_path"])
            completed = subprocess.run(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            if completed.returncode != 0:
                blockers.append(f"failed to remove lane {lane['lane']['id']} worktree: {completed.stderr.strip()}")
                removed_worktrees.append({**teardown, "removed": False, "stderr": completed.stderr.strip()})
                break
            removed_worktrees.append({**teardown, "removed": True})

    facts["manege_teardown_lane_count"] = str(len(lanes))
    facts["manege_teardown_dry_run"] = "true" if dry_run else "false"
    worktrees_removed = any(item.get("removed") for item in removed_worktrees)
    report.update(
        {
            "status": "blocked" if blockers else "planned" if dry_run else "teardown_complete",
            "dry_run": dry_run,
            "allow_dirty_worktree": allow_dirty_worktree,
            "lanes": lanes,
            "planned_teardowns": planned_teardowns,
            "removed_worktrees": removed_worktrees,
            "write_boundary": {
                "writes": worktrees_removed,
                "worktrees_removed": worktrees_removed,
                "local_branch_deleted": False,
                "branch_pushed": False,
                "pull_request_opened": False,
                "merge_performed": False,
                "release_performed": False,
                "external_calls": False,
            },
        }
    )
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
    if getattr(args, "manege_command", None) == "run":
        return _manege_run(args)
    if getattr(args, "manege_command", None) == "handoff":
        return _manege_handoff(args)
    if getattr(args, "manege_command", None) == "worker-registry":
        return _manege_worker_registry(args)
    if getattr(args, "manege_command", None) == "handoff-gate":
        return _manege_handoff_gate(args)
    if getattr(args, "manege_command", None) == "launch":
        return _manege_launch(args)
    if getattr(args, "manege_command", None) == "worker-output":
        return _manege_worker_output(args)
    if getattr(args, "manege_command", None) == "runtime-adapter":
        return _manege_runtime_adapter(args)
    if getattr(args, "manege_command", None) == "runtime-invoke":
        return _manege_runtime_invoke(args)
    if getattr(args, "manege_command", None) == "session-ref":
        return _manege_session_ref(args)
    if getattr(args, "manege_command", None) == "admit-worker":
        return _manege_admit_worker(args)
    if getattr(args, "manege_command", None) == "gate":
        return _manege_gate(args)
    if getattr(args, "manege_command", None) == "sequence":
        return _manege_sequence(args)
    if getattr(args, "manege_command", None) == "report":
        return _manege_report(args)
    if getattr(args, "manege_command", None) == "rebase":
        return _manege_rebase(args)
    if getattr(args, "manege_command", None) == "integrate":
        return _manege_integrate(args)
    if getattr(args, "manege_command", None) == "status":
        return _manege_status(args)
    if getattr(args, "manege_command", None) == "teardown":
        return _manege_teardown(args)
    return _manege_plan(args)
