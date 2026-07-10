"""Read-only Embranchements branch and worktree planning commands."""

from __future__ import annotations

import hashlib
import re
import subprocess
from argparse import Namespace
from pathlib import Path, PurePosixPath
from typing import Any

from .artifacts import validate_artifact
from .reporting import emit_report
from .status import collect_status

EMBRANCHEMENTS_STRATEGIES = (
    "current-branch",
    "new-branch",
    "new-worktree",
    "existing-worktree",
    "carry-uncommitted-to-new-worktree",
)
EMBRANCHEMENTS_PR_KINDS = ("feature", "release", "promotion")


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _slug(value: str) -> str:
    text = re.sub(r"[^a-zA-Z0-9._/-]+", "-", value.strip()).strip("-").lower()
    text = text.replace("/", "-")
    return text or "embranchements"


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def _branch_exists(repo: Path, branch: str) -> bool:
    if not branch:
        return False
    result = _git(repo, "show-ref", "--verify", "--quiet", f"refs/heads/{branch}")
    return result.returncode == 0


def _dirty_status(repo: Path) -> tuple[bool, list[str], str]:
    result = _git(repo, "status", "--porcelain=v1", "--untracked-files=all")
    if result.returncode != 0:
        return False, [], result.stderr.strip() or "git status failed"
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    return bool(lines), lines, ""


def _current_branch(repo: Path, fallback: str = "") -> str:
    result = _git(repo, "branch", "--show-current")
    if result.returncode == 0:
        branch = result.stdout.strip()
        if branch:
            return branch
    return fallback


def _path_label(repo: Path, path: Path) -> tuple[str, str]:
    repo_resolved = repo.resolve()
    path_resolved = path.resolve()
    try:
        relative = path_resolved.relative_to(repo_resolved)
    except ValueError:
        pass
    else:
        if str(relative) == ".":
            return ".", "repo"
        return PurePosixPath(*relative.parts).as_posix(), "repo"

    parent = repo_resolved.parent
    try:
        relative = path_resolved.relative_to(parent)
    except ValueError:
        digest = hashlib.sha256(str(path_resolved).encode("utf-8")).hexdigest()[:12]
        return f"private-worktree:{digest}", "private_alias"
    return PurePosixPath("..", *relative.parts).as_posix(), "repo_parent"


def _planned_worktree_path(branch: str, provided: object) -> str:
    raw = _text(provided)
    if raw:
        return raw
    branch_slug = _slug(branch or "branch")
    return f"../worktrees/{branch_slug}"


def _path_is_absolute(value: str) -> bool:
    return bool(value) and Path(value).is_absolute()


def _parse_worktree_porcelain(stdout: str, repo: Path) -> list[dict[str, Any]]:
    records: list[dict[str, str]] = []
    current: dict[str, str] = {}
    for line in stdout.splitlines():
        if not line.strip():
            if current:
                records.append(current)
                current = {}
            continue
        if line.startswith("worktree "):
            if current:
                records.append(current)
            current = {"path": line[len("worktree ") :]}
        elif line.startswith("HEAD "):
            current["head"] = line[len("HEAD ") :]
        elif line.startswith("branch "):
            branch_ref = line[len("branch ") :]
            current["branch_ref"] = branch_ref
            current["branch"] = branch_ref.removeprefix("refs/heads/")
        elif line == "detached":
            current["detached"] = "true"
        elif line == "bare":
            current["bare"] = "true"
    if current:
        records.append(current)

    inventory: list[dict[str, Any]] = []
    for record in records:
        raw_path = Path(record.get("path", ""))
        label, label_kind = _path_label(repo, raw_path)
        inventory.append(
            {
                "path": label,
                "path_kind": label_kind,
                "branch": record.get("branch") or None,
                "head": record.get("head", "")[:12] or None,
                "detached": record.get("detached") == "true",
                "bare": record.get("bare") == "true",
                "is_current": raw_path.resolve() == repo.resolve(),
                "_private_path": raw_path,
            }
        )
    return inventory


def _worktrees(repo: Path) -> tuple[list[dict[str, Any]], str]:
    result = _git(repo, "worktree", "list", "--porcelain")
    if result.returncode != 0:
        return [], result.stderr.strip() or "git worktree list failed"
    return _parse_worktree_porcelain(result.stdout, repo), ""


def _public_worktrees(worktrees: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{key: value for key, value in item.items() if not key.startswith("_")} for item in worktrees]


def _find_worktree_by_branch(worktrees: list[dict[str, Any]], branch: str, repo: Path) -> dict[str, Any] | None:
    for item in worktrees:
        if item.get("branch") == branch:
            return item
    return None


def _find_worktree_by_path(worktrees: list[dict[str, Any]], path: str, repo: Path) -> dict[str, Any] | None:
    if not path:
        return None
    requested = Path(path)
    if not requested.is_absolute():
        requested = repo / requested
    try:
        requested_resolved = requested.resolve()
    except OSError:
        requested_resolved = requested.absolute()
    for item in worktrees:
        raw_path = item.get("_private_path")
        if isinstance(raw_path, Path) and raw_path.resolve() == requested_resolved:
            return item
    return None


def _release_flow(args: Namespace) -> dict[str, Any]:
    stable_branch = _text(getattr(args, "stable_branch", None)) or "main"
    integration_branch = _text(getattr(args, "base", None)) or "dev"
    return {
        "feature_pr_target": integration_branch,
        "release_pr_target": stable_branch,
        "promotion_pr_target": stable_branch,
        "tag_source": stable_branch,
        "review_unit": "pull_request",
        "worktree_review_unit": False,
    }


def _validate_release_flow(flow: dict[str, Any], blockers: list[str], checks: list[dict[str, str]]) -> None:
    starting = len(blockers)
    if flow["feature_pr_target"] != "dev":
        blockers.append("Embranchements release_flow.feature_pr_target must be dev")
    if flow["release_pr_target"] != "main":
        blockers.append("Embranchements release_flow.release_pr_target must be main")
    if flow["tag_source"] != "main":
        blockers.append("Embranchements release_flow.tag_source must be main")
    status = "passed" if len(blockers) == starting else "blocked"
    detail = f"feature={flow['feature_pr_target']} release={flow['release_pr_target']} tags={flow['tag_source']}"
    checks.append(_check("embranchements_release_flow", status, detail))


def _planned_branch(args: Namespace, current_branch: str) -> str:
    explicit = _text(getattr(args, "branch", None))
    if explicit:
        return explicit
    strategy = _text(getattr(args, "strategy", None)) or "current-branch"
    task = _text(getattr(args, "task", None))
    if strategy == "current-branch":
        return current_branch
    if task:
        return f"speculoos/{task}"
    return ""


def _artifact_proposal(
    args: Namespace,
    strategy: str,
    branch: str,
    worktree_path: str,
    carry_uncommitted: bool,
    release_flow: dict[str, Any],
    status: str,
) -> dict[str, Any]:
    task = _text(getattr(args, "task", None)) or _slug(branch or strategy)
    return {
        "schema_version": "0.1",
        "kind": "embranchements",
        "id": task,
        "task_id": task,
        "status": status,
        "orchestration": {
            "workflow_owner": "speculoos",
            "conversation_owner": "cli",
            "agent_adapter": "codex",
            "model_profile": "boussole/planning",
        },
        "fil_ariane": [{"path": "docs/carte-blanche-roadmap.md"}],
        "strategy": strategy,
        "base_branch": _text(getattr(args, "base", None)) or "dev",
        "target_branch": branch,
        "worktree_policy": {
            "strategy": strategy,
            "planned_worktree": None if strategy in {"current-branch", "new-branch"} else worktree_path or None,
            "absolute_paths_in_committed_metadata": False,
        },
        "carry_uncommitted": carry_uncommitted,
        "cleanup_policy": _text(getattr(args, "cleanup_policy", None)) or "plan-before-apply",
        "release_flow": release_flow,
    }


def collect_embranchements_plan(args: Namespace) -> dict[str, Any]:
    status = collect_status(args.repo, args.base, args.repo_slug)
    repo = Path(status["repo"])
    facts = dict(status["facts"])
    warnings = list(status["warnings"])
    blockers = list(status["blockers"])
    checks: list[dict[str, str]] = list(status["checks"])

    strategy = _text(getattr(args, "strategy", None)) or "current-branch"
    pr_kind = _text(getattr(args, "pr_kind", None)) or "feature"
    current_branch = _current_branch(repo, facts.get("branch", ""))
    branch = _planned_branch(args, current_branch)
    worktree_path = _planned_worktree_path(branch, getattr(args, "worktree_path", None))
    carry_uncommitted = bool(getattr(args, "carry_uncommitted", False))
    allow_dirty_current = bool(getattr(args, "allow_dirty_current", False))

    facts["embranchements_strategy"] = strategy
    facts["embranchements_pr_kind"] = pr_kind
    facts["embranchements_current_branch"] = current_branch or "missing"
    facts["embranchements_planned_branch"] = branch or "missing"

    dirty, dirty_entries, dirty_error = _dirty_status(repo)
    facts["embranchements_dirty_current_worktree"] = "true" if dirty else "false"
    facts["embranchements_dirty_entry_count"] = str(len(dirty_entries))
    if dirty_error:
        blockers.append(f"cannot inspect current worktree dirtiness: {dirty_error}")
        checks.append(_check("embranchements_worktree_dirty", "blocked", dirty_error))
    else:
        checks.append(_check("embranchements_worktree_dirty", "warning" if dirty else "passed", str(len(dirty_entries))))

    worktrees, worktree_error = _worktrees(repo)
    if worktree_error:
        blockers.append(f"cannot inspect git worktrees: {worktree_error}")
        checks.append(_check("embranchements_worktrees", "blocked", worktree_error))
    else:
        facts["embranchements_existing_worktree_count"] = str(len(worktrees))
        checks.append(_check("embranchements_worktrees", "passed", str(len(worktrees))))

    checked_out = _find_worktree_by_branch(worktrees, branch, repo) if branch else None
    checked_out_anywhere = bool(checked_out)
    checked_out_elsewhere = bool(checked_out and not checked_out.get("is_current"))
    facts["embranchements_branch_checked_out"] = "true" if checked_out_anywhere else "false"
    facts["embranchements_branch_checked_out_elsewhere"] = "true" if checked_out_elsewhere else "false"
    checks.append(
        _check(
            "embranchements_branch_checkout",
            "blocked" if checked_out_anywhere and strategy == "new-worktree" else "passed",
            branch or "missing",
        )
    )
    if checked_out_anywhere and strategy == "new-worktree":
        blockers.append(f"planned branch is already checked out in a worktree: {branch}")

    if strategy not in EMBRANCHEMENTS_STRATEGIES:
        blockers.append(f"unsupported Embranchements strategy: {strategy}")
        checks.append(_check("embranchements_strategy", "blocked", strategy or "missing"))
    else:
        checks.append(_check("embranchements_strategy", "passed", strategy))

    if pr_kind not in EMBRANCHEMENTS_PR_KINDS:
        blockers.append(f"unsupported Embranchements PR kind: {pr_kind}")
        checks.append(_check("embranchements_pr_kind", "blocked", pr_kind or "missing"))
    else:
        checks.append(_check("embranchements_pr_kind", "passed", pr_kind))

    if not branch:
        blockers.append("embranchements plan needs --branch or --task for non-current strategies")
        checks.append(_check("embranchements_planned_branch", "blocked", "missing"))
    elif strategy == "current-branch" and branch != current_branch:
        blockers.append("current-branch strategy must use the current branch")
        checks.append(_check("embranchements_planned_branch", "blocked", branch))
    else:
        checks.append(_check("embranchements_planned_branch", "passed", branch or "missing"))

    branch_exists = _branch_exists(repo, branch)
    facts["embranchements_planned_branch_exists"] = "true" if branch_exists else "false"
    if strategy == "new-branch" and branch_exists:
        blockers.append(f"new-branch strategy cannot reuse existing branch: {branch}")
        checks.append(_check("embranchements_new_branch", "blocked", branch))
    else:
        checks.append(_check("embranchements_new_branch", "passed", "not-existing" if not branch_exists else "existing"))

    if dirty and strategy in {"current-branch", "new-branch"} and not allow_dirty_current:
        blockers.append(f"{strategy} strategy requires a clean current worktree or --allow-dirty-current")
    if dirty and strategy == "carry-uncommitted-to-new-worktree" and not carry_uncommitted:
        blockers.append("carry-uncommitted-to-new-worktree strategy requires --carry-uncommitted")
    if not dirty and strategy == "carry-uncommitted-to-new-worktree":
        warnings.append("carry-uncommitted-to-new-worktree selected, but current worktree is clean")

    if carry_uncommitted and strategy != "carry-uncommitted-to-new-worktree":
        warnings.append("--carry-uncommitted is only modeled by carry-uncommitted-to-new-worktree")
    checks.append(
        _check(
            "embranchements_carry_uncommitted",
            "passed" if carry_uncommitted or strategy != "carry-uncommitted-to-new-worktree" else "blocked",
            "true" if carry_uncommitted else "false",
        )
    )

    if strategy in {"new-worktree", "carry-uncommitted-to-new-worktree"}:
        if _path_is_absolute(worktree_path):
            blockers.append("embranchements plan --worktree-path must be relative; absolute host paths stay private")
            checks.append(_check("embranchements_worktree_path", "blocked", "absolute"))
        else:
            checks.append(_check("embranchements_worktree_path", "passed", worktree_path))

    existing_worktree = None
    if strategy == "existing-worktree":
        existing_worktree = _find_worktree_by_path(worktrees, worktree_path, repo) or checked_out
        if existing_worktree is None:
            blockers.append("existing-worktree strategy needs --worktree-path or --branch matching an existing worktree")
            checks.append(_check("embranchements_existing_worktree", "blocked", branch or worktree_path))
        else:
            checks.append(_check("embranchements_existing_worktree", "passed", str(existing_worktree.get("path"))))

    flow = _release_flow(args)
    _validate_release_flow(flow, blockers, checks)
    pr_target = flow["feature_pr_target"] if pr_kind == "feature" else flow["release_pr_target"]
    facts["embranchements_pr_target_branch"] = pr_target

    artifact_status = "blocked" if blockers else "ready"
    artifact = _artifact_proposal(args, strategy, branch, worktree_path, carry_uncommitted, flow, artifact_status)
    artifact_validation = validate_artifact(artifact, "embranchements")
    facts.update({f"embranchements_{key}": value for key, value in artifact_validation["facts"].items()})
    warnings.extend(artifact_validation["warnings"])
    blockers.extend(artifact_validation["blockers"])
    checks.extend(artifact_validation["checks"])

    plan = {
        "strategy": strategy,
        "pr_kind": pr_kind,
        "current_branch": current_branch or None,
        "planned_branch": branch or None,
        "branch_exists": branch_exists,
        "branch_checked_out_elsewhere": checked_out_elsewhere,
        "dirty_current_worktree": dirty,
        "dirty_entry_count": len(dirty_entries),
        "worktree": {
            "planned_path": None if strategy in {"current-branch", "new-branch"} else worktree_path,
            "existing": _public_worktrees([existing_worktree])[0] if existing_worktree else None,
            "absolute_paths_in_committed_metadata": False,
        },
        "pull_request": {
            "target_base": pr_target,
            "review_unit": "pull_request",
            "worktree_review_unit": False,
        },
        "release_flow": flow,
        "writes": False,
        "apply_required_for_creation": True,
    }

    return {
        "command": "embranchements plan",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
        "plan": plan,
        "worktrees": _public_worktrees(worktrees),
        "artifact_proposal": artifact,
    }


def embranchements_command(args: Namespace) -> int:
    action = getattr(args, "embranchements_command", None)
    if action == "plan":
        report = collect_embranchements_plan(args)
    else:
        report = {
            "command": "embranchements",
            "repo": ".",
            "repo_slug": getattr(args, "repo_slug", None),
            "status": "blocked",
            "facts": {},
            "warnings": [],
            "blockers": ["embranchements command needs a subcommand such as plan"],
            "checks": [_check("embranchements_subcommand", "blocked", "missing")],
        }
    emit_report(report, getattr(args, "json", False))
    return 1 if report["blockers"] else 0
