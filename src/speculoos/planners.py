"""Dry-run workflow planners."""

from __future__ import annotations

import re
from argparse import Namespace
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from .preflight import collect_preflight
from .reporting import emit_report
from .status import collect_status
from .surfaces import add_project_content, broker_repo_alias, load_github_surface, needs_project_sync, update_issue


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _missing(value: object) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, list):
        return len(value) == 0
    return False


def _positive_int(value: object) -> int | None:
    try:
        parsed = int(str(value))
    except (TypeError, ValueError):
        return None
    if parsed <= 0:
        return None
    return parsed


def _read_yaml_mapping(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _write_yaml_mapping(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")


_YAML_KEY_RE = re.compile(r"^(\s*)([A-Za-z_][A-Za-z0-9_-]*):")


def _yaml_scalar(value: object) -> str:
    if value is None:
        return "null"
    if value == []:
        return "[]"
    if isinstance(value, bool):
        return "true" if value else "false"
    text = str(value)
    if re.fullmatch(r"[A-Za-z0-9_./:@+-]+", text):
        return text
    return "'" + text.replace("'", "''") + "'"


def _find_yaml_path_line(lines: list[str], path: list[str]) -> tuple[int, int] | None:
    stack: list[str] = []
    for index, line in enumerate(lines):
        match = _YAML_KEY_RE.match(line)
        if not match:
            continue
        indent = len(match.group(1))
        if indent % 2 != 0:
            continue
        level = indent // 2
        stack = stack[:level]
        key = match.group(2)
        current_path = stack + [key]
        if current_path == path:
            return index, indent
        stack = current_path
    return None


def _upsert_yaml_scalar(text: str, path: list[str], value: object) -> str:
    lines = text.splitlines()
    found = _find_yaml_path_line(lines, path)
    if found is not None:
        index, indent = found
        lines[index] = f"{' ' * indent}{path[-1]}: {_yaml_scalar(value)}"
        return "\n".join(lines) + "\n"

    parent = _find_yaml_path_line(lines, path[:-1])
    if parent is None:
        return text
    parent_index, parent_indent = parent
    insert_at = len(lines)
    for index in range(parent_index + 1, len(lines)):
        line = lines[index]
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" "))
        if indent <= parent_indent:
            insert_at = index
            break
    child_indent = parent_indent + 2
    lines.insert(insert_at, f"{' ' * child_indent}{path[-1]}: {_yaml_scalar(value)}")
    return "\n".join(lines) + "\n"


def _top_level_block_bounds(lines: list[str], key: str) -> tuple[int, int] | None:
    start = None
    for index, line in enumerate(lines):
        if line.startswith(f"{key}:"):
            start = index
            break
    if start is None:
        return None
    end = len(lines)
    for index in range(start + 1, len(lines)):
        line = lines[index]
        if line and not line.startswith((" ", "-")):
            end = index
            break
    return start, end


def _replace_top_level_block(text: str, key: str, block: str, *, after_key: str | None = None) -> str:
    lines = text.splitlines()
    replacement = block.rstrip("\n").splitlines()
    bounds = _top_level_block_bounds(lines, key)
    if bounds is not None:
        start, end = bounds
        lines[start:end] = replacement
        return "\n".join(lines) + "\n"
    if after_key:
        after = _top_level_block_bounds(lines, after_key)
        if after is not None:
            _, end = after
            lines[end:end] = replacement
            return "\n".join(lines) + "\n"
    lines.extend(replacement)
    return "\n".join(lines) + "\n"


def _append_yaml_list_item(text: str, key: str, item: str) -> str:
    if item in text:
        return text
    lines = text.splitlines()
    bounds = _top_level_block_bounds(lines, key)
    rendered = f"  - {_yaml_scalar(item)}"
    if bounds is None:
        lines.extend([f"{key}:", rendered])
        return "\n".join(lines) + "\n"
    _, end = bounds
    lines.insert(end, rendered)
    return "\n".join(lines) + "\n"


def _clean_scalar(value: object) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    return "" if text.lower() in {"", "null", "~"} else text


def _task_id_is_safe(task: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", task))


def _append_unique(lines: list[Any], text: str) -> None:
    if text not in [str(line) for line in lines]:
        lines.append(text)


def _is_closeout_task(task_id: str, task_payload: dict[str, Any]) -> bool:
    title = str(task_payload.get("title") or "")
    return "closeout" in task_id.lower() or "closeout" in title.lower()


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


def cockpit_plan_command(args: Namespace) -> int:
    status = collect_status(args.repo, args.base, args.repo_slug)
    facts = dict(status["facts"])
    blockers = list(status["blockers"])
    warnings = list(status["warnings"])
    checks: list[dict[str, str]] = []

    task = str(args.task or "unknown").strip()
    branch = str(args.branch or (f"speculoos/{task}" if task != "unknown" else "unknown")).strip()
    timeout = _positive_int(getattr(args, "timeout_seconds", None))
    allowed_paths = list(getattr(args, "allowed_paths", None) or [])
    validations = list(getattr(args, "validations", None) or [])
    evidence_dir = str(getattr(args, "evidence_dir", "") or "").strip()
    merge_approval = str(getattr(args, "merge_approval", "") or "").strip()

    facts.update(
        {
            "task": task,
            "planned_branch": branch,
            "executor": str(args.executor or "unknown"),
            "allowed_path_count": str(len(allowed_paths)),
            "validation_count": str(len(validations)),
            "evidence_dir": evidence_dir or "missing",
            "merge_approval": merge_approval or "missing",
            "timeout_seconds": str(timeout or "missing"),
            "worker_execution": "not-performed",
            "worker_authority": "evidence-only",
        }
    )

    required = {
        "task": args.task,
        "title": getattr(args, "title", None),
        "executor": args.executor,
        "allowed_path": allowed_paths,
        "evidence_dir": evidence_dir,
        "validation": validations,
        "merge_approval": merge_approval,
    }
    for name, value in required.items():
        if _missing(value):
            blockers.append(f"missing --{name.replace('_', '-')}")

    if timeout is None:
        blockers.append("missing positive --timeout-seconds")

    repo_root = Path(status["repo"])
    if facts.get("worktree") == "dirty":
        blockers.append("worktree must be clean before cockpit planning")
    if task != "unknown" and (repo_root / ".speculoos" / "tasks" / f"{task}.yaml").exists():
        warnings.append(f"task metadata already exists: .speculoos/tasks/{task}.yaml")

    if merge_approval and merge_approval != "strict-user-api":
        blockers.append("--merge-approval must be strict-user-api for this lane")

    checks.extend(
        [
            _check("task_boundary", "blocked" if _missing(args.task) else "passed", task),
            _check("executor_selected", "blocked" if _missing(args.executor) else "passed", facts["executor"]),
            _check("allowed_paths", "blocked" if not allowed_paths else "passed", str(len(allowed_paths))),
            _check("evidence_dir", "blocked" if not evidence_dir else "passed", evidence_dir or "missing"),
            _check("validation_plan", "blocked" if not validations else "passed", str(len(validations))),
            _check("timeout_limit", "blocked" if timeout is None else "passed", str(timeout or "missing")),
            _check(
                "merge_approval_gate",
                "passed" if merge_approval == "strict-user-api" else "blocked",
                merge_approval or "missing",
            ),
            _check("executor_authority", "passed", "worker output is evidence, not truth"),
            _check("execution_boundary", "passed", "no worker execution performed"),
        ]
    )

    planned = [
        f"start task {task}",
        f"create or reuse branch {branch}",
        f"select executor {args.executor or 'unknown'} with timeout {timeout or 'missing'} seconds",
        "restrict worker changes to the allowed path list",
        f"store executor evidence under {evidence_dir or 'missing'}",
        "run configured validations before publication",
        "publish PR only after local validation and evidence review",
        "require exact strict user_api merge approval before merge",
        "close out task, Project item, and repo-local metadata after merge",
    ]
    report = _plan_report("cockpit-plan", args, facts, checks, blockers, warnings, planned)
    report["executor_contract"] = {
        "executor": args.executor or "unknown",
        "allowed_paths": allowed_paths,
        "evidence_dir": evidence_dir or None,
        "timeout_seconds": timeout,
        "validations": validations,
        "worker_may_merge": False,
        "worker_may_publish": False,
        "worker_output_role": "evidence",
    }
    emit_report(report, args.json)
    return 1 if report["blockers"] else 0


def _close_merged_task_surface_sync(
    *,
    args: Namespace,
    status: dict[str, Any],
    facts: dict[str, str],
    blockers: list[str],
    warnings: list[str],
    checks: list[dict[str, str]],
    planned: list[str],
) -> int:
    root = Path(status["repo"])
    manifest_path = root / ".speculoos" / "manifest.yaml"
    github_path = root / ".speculoos" / "surfaces" / "github.yaml"
    vibe_path = root / ".speculoos" / "surfaces" / "vibe-kanban.yaml"

    manifest = _read_yaml_mapping(manifest_path)
    github_surface = _read_yaml_mapping(github_path)
    vibe_surface = _read_yaml_mapping(vibe_path)
    github_current = github_surface.get("current_task")
    if not isinstance(github_current, dict):
        github_current = {}
    vibe_task = vibe_surface.get("task")
    if not isinstance(vibe_task, dict):
        vibe_task = {}

    task_id = (
        _clean_scalar(getattr(args, "task", None))
        or _clean_scalar(manifest.get("canonical_task"))
        or _clean_scalar(github_current.get("id"))
        or _clean_scalar(vibe_task.get("speculoos_task"))
    )
    task_path = root / ".speculoos" / "tasks" / f"{task_id}.yaml" if task_id and _task_id_is_safe(task_id) else None
    task_payload = _read_yaml_mapping(task_path) if task_path else {}
    task_github = task_payload.get("github")
    if not isinstance(task_github, dict):
        task_github = {}

    issue = _clean_scalar(getattr(args, "issue", None)) or _clean_scalar(github_current.get("issue")) or _clean_scalar(
        task_github.get("issue")
    )
    pr = _clean_scalar(getattr(args, "pr", None)) or _clean_scalar(github_current.get("pull_request")) or _clean_scalar(
        task_github.get("pull_request")
    )
    project_item = (
        _clean_scalar(getattr(args, "project_item", None))
        or _clean_scalar(github_current.get("project_item"))
        or _clean_scalar(github_current.get("pull_request_project_item"))
        or _clean_scalar(task_github.get("project_item"))
        or _clean_scalar(task_github.get("pull_request_project_item"))
    )
    merge_commit = _clean_scalar(getattr(args, "merge_commit", None)).lower()
    project_status = _clean_scalar(getattr(args, "github_project_status", None))
    issue_state = _clean_scalar(getattr(args, "github_issue_state", None))
    apply_changes = bool(getattr(args, "apply", False))
    dry_run_requested = bool(getattr(args, "dry_run", False))

    facts.update(
        {
            "surface_sync_mode": "close-merged-task",
            "write_mode": "apply" if apply_changes else "dry-run",
            "task": task_id or "missing",
            "pull_request": pr or "missing",
            "merge_commit": merge_commit or "missing",
            "project_item": project_item or "missing",
            "github_project_status": project_status or "missing",
            "github_issue": issue or "none",
            "github_issue_state": issue_state or "none",
        }
    )

    if not task_id:
        blockers.append("surface-sync --close-merged-task needs --task or recorded active task")
    elif not _task_id_is_safe(task_id):
        blockers.append("surface-sync --close-merged-task got an unsafe task id")
    elif task_path is not None and not task_path.exists():
        blockers.append(f"missing task metadata: {task_path.relative_to(root)}")

    if not pr:
        blockers.append("surface-sync --close-merged-task needs --pr or recorded current_task pull_request")
    if apply_changes and dry_run_requested:
        blockers.append("surface-sync --close-merged-task cannot combine --apply and --dry-run")
    if not re.fullmatch(r"[0-9a-f]{40}", merge_commit):
        blockers.append("surface-sync --close-merged-task needs a full lowercase --merge-commit")
    if not project_item:
        blockers.append("surface-sync --close-merged-task needs --project-item or recorded Project item")
    if project_status.lower() != "done":
        blockers.append("surface-sync --close-merged-task needs --github-project-status Done")
    if issue and issue_state.lower() != "closed":
        blockers.append("surface-sync --close-merged-task needs --github-issue-state closed for the recorded issue")

    changes = [
        {
            "path": ".speculoos/manifest.yaml",
            "action": "clear_active_task",
            "detail": "set canonical_task and working_branch to null; return status to idle",
        },
        {
            "path": ".speculoos/surfaces/github.yaml",
            "action": "clear_current_task",
            "detail": "set current_task to null and keep last_closeout_task only for closeout tasks",
        },
        {
            "path": ".speculoos/surfaces/vibe-kanban.yaml",
            "action": "clear_task_mirror",
            "detail": "set local Vibe mirror task status to idle with no active speculoos_task",
        },
        {
            "path": f".speculoos/tasks/{task_id}.yaml" if task_id else ".speculoos/tasks/<task>.yaml",
            "action": "record_merged_closeout",
            "detail": "mark task merged and record merge/project/issue closeout evidence",
        },
    ]
    planned.extend(
        [
            "verify explicit PR merge evidence before repo-local metadata writes",
            "verify Project item status is Done before clearing active task metadata",
            "verify recorded issue is closed when an issue exists",
            "write repo-local idle state only when --apply is passed",
        ]
    )

    evidence_detail = f"PR {pr or 'unknown'} / Project {project_status or 'unknown'} / issue {issue_state or 'none'}"
    checks.extend(
        [
            _check("closeout_task_identity", "blocked" if not task_id else "passed", task_id or "missing"),
            _check("closeout_pr_merge_evidence", "blocked" if not pr or not merge_commit else "passed", merge_commit),
            _check("closeout_project_done", "passed" if project_status.lower() == "done" else "blocked", project_status or "missing"),
            _check("closeout_issue_closed", "passed" if not issue or issue_state.lower() == "closed" else "blocked", evidence_detail),
            _check("repo_metadata_write_boundary", "passed" if apply_changes else "planned", "explicit --apply" if apply_changes else "dry-run"),
        ]
    )

    if apply_changes and not blockers and task_path is not None:
        manifest_text = manifest_path.read_text(encoding="utf-8")
        manifest_text = _upsert_yaml_scalar(manifest_text, ["canonical_task"], None)
        manifest_text = _upsert_yaml_scalar(manifest_text, ["repository", "working_branch"], None)
        manifest_text = _upsert_yaml_scalar(manifest_text, ["status", "phase"], "idle")
        manifest_text = _upsert_yaml_scalar(manifest_text, ["status", "pret_a_coder"], "idle")
        manifest_text = _upsert_yaml_scalar(manifest_text, ["status", "blocker_summary"], [])
        manifest_text = _upsert_yaml_scalar(manifest_text, ["surfaces", "github_pull_request", "status"], "none-active")
        manifest_text = _upsert_yaml_scalar(manifest_text, ["surfaces", "github_pull_request", "head_branch"], None)
        manifest_path.write_text(manifest_text, encoding="utf-8")

        github_text = github_path.read_text(encoding="utf-8")
        github_text = _replace_top_level_block(github_text, "current_task", "current_task: null\n")
        if _is_closeout_task(task_id, task_payload):
            last_closeout_block = "\n".join(
                [
                    "last_closeout_task:",
                    f"  id: {_yaml_scalar(task_id)}",
                    f"  issue: {_yaml_scalar(issue or None)}",
                    f"  pull_request: {_yaml_scalar(int(pr) if pr.isdigit() else pr)}",
                    f"  project_item: {_yaml_scalar(project_item or None)}",
                    f"  issue_project_item: {_yaml_scalar(task_github.get('issue_project_item'))}",
                    "  pull_request_project_item: "
                    f"{_yaml_scalar(task_github.get('pull_request_project_item') or project_item or None)}",
                    f"  branch: {_yaml_scalar(task_payload.get('branch'))}",
                    "  status: Done",
                ]
            )
            github_text = _replace_top_level_block(
                github_text,
                "last_closeout_task",
                last_closeout_block,
                after_key="current_task",
            )
        github_path.write_text(github_text, encoding="utf-8")

        vibe_text = vibe_path.read_text(encoding="utf-8")
        vibe_text = _upsert_yaml_scalar(vibe_text, ["task", "status"], "idle")
        vibe_text = _upsert_yaml_scalar(vibe_text, ["task", "id"], None)
        vibe_text = _upsert_yaml_scalar(vibe_text, ["task", "speculoos_task"], None)
        vibe_text = _upsert_yaml_scalar(vibe_text, ["task", "command"], None)
        vibe_path.write_text(vibe_text, encoding="utf-8")

        task_text = task_path.read_text(encoding="utf-8")
        task_text = _upsert_yaml_scalar(task_text, ["status"], "merged")
        task_text = _upsert_yaml_scalar(task_text, ["github", "pull_request"], int(pr) if pr.isdigit() else pr)
        if issue:
            task_text = _upsert_yaml_scalar(task_text, ["github", "issue"], int(issue) if issue.isdigit() else issue)
        task_text = _upsert_yaml_scalar(task_text, ["github", "project_item"], project_item or task_github.get("project_item"))
        task_text = _upsert_yaml_scalar(
            task_text,
            ["github", "pull_request_project_item"],
            task_github.get("pull_request_project_item") or project_item or None,
        )
        task_text = _upsert_yaml_scalar(task_text, ["github", "project_status"], "Done")
        task_text = _upsert_yaml_scalar(task_text, ["github", "merge_commit"], merge_commit)
        if issue:
            task_text = _upsert_yaml_scalar(task_text, ["github", "issue_state"], "closed")
        task_text = _append_yaml_list_item(task_text, "evidence", f"PR #{pr} merged with merge commit {merge_commit}")
        if issue:
            task_text = _append_yaml_list_item(task_text, "evidence", f"issue #{issue} closed as completed")
        task_text = _append_yaml_list_item(task_text, "evidence", f"Project item {project_item} moved to Done")
        task_text = _append_yaml_list_item(
            task_text,
            "evidence",
            "surface-sync --close-merged-task cleared repo-local active task metadata",
        )
        task_path.write_text(task_text, encoding="utf-8")

    report = {
        "command": "surface-sync",
        "repo": status["repo"],
        "repo_slug": args.repo_slug,
        "task": task_id or getattr(args, "task", None),
        "status": "blocked" if blockers else "synced" if apply_changes else "ok",
        "applied": bool(apply_changes and not blockers),
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
        "planned_actions": planned,
        "changes": changes,
    }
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
    if getattr(args, "close_merged_task", False):
        return _close_merged_task_surface_sync(
            args=args,
            status=status,
            facts=facts,
            blockers=blockers,
            warnings=warnings,
            checks=checks,
            planned=planned,
        )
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
        dry_run = getattr(args, "dry_run", False)
        facts["dry_run"] = "true" if dry_run else "false"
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
            if dry_run:
                checks.append(_check("github_project_issue_sync", "planned", "dry-run"))
            else:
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
            if dry_run:
                checks.append(_check("github_project_pr_sync", "planned", "dry-run"))
            else:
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

        credential_detail = (
            "dry-run; host-side broker not called"
            if dry_run
            else "used host-side broker; no tokens in CLI output"
            if sync_results
            else "no broker call needed"
        )
        report = {
            "command": "surface-sync",
            "repo": status["repo"],
            "repo_slug": args.repo_slug,
            "task": args.task,
            "status": "blocked" if blockers else "ok" if dry_run else "synced",
            "facts": facts,
            "warnings": warnings,
            "blockers": blockers,
            "checks": checks + [_check("credential_boundary", "passed", credential_detail)],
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
