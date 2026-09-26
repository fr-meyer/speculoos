"""Dry-run workflow planners."""

from __future__ import annotations

import io
import re
from argparse import Namespace
from datetime import date
from pathlib import Path
from typing import Any

import yaml
from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq

from .preflight import collect_preflight
from .reporting import emit_report
from .runtime_gate import collect_task_runtime_gate
from .status import collect_status
from .surfaces import add_project_content, broker_repo_alias, load_github_surface, needs_project_sync, update_issue
from .validation import metadata_closeout_residue_gate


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


def _round_trip_yaml() -> YAML:
    def represent_none(representer: Any, data: object) -> Any:
        return representer.represent_scalar("tag:yaml.org,2002:null", "null")

    yaml_rt = YAML()
    yaml_rt.preserve_quotes = True
    yaml_rt.width = 4096
    yaml_rt.indent(mapping=2, sequence=4, offset=2)
    yaml_rt.representer.add_representer(type(None), represent_none)
    return yaml_rt


def _load_round_trip_mapping(path: Path) -> CommentedMap:
    yaml_rt = _round_trip_yaml()
    payload = yaml_rt.load(path.read_text(encoding="utf-8"))
    return payload if isinstance(payload, CommentedMap) else CommentedMap()


def _top_level_block_ranges(text: str) -> dict[str, tuple[int, int]]:
    keys: list[tuple[str, int]] = []
    offset = 0
    for line in text.splitlines(keepends=True):
        match = re.match(r"^([A-Za-z0-9_-]+):(?:\s|$)", line)
        if match:
            keys.append((match.group(1), offset))
        offset += len(line)
    return {
        key: (start, keys[index + 1][1] if index + 1 < len(keys) else len(text))
        for index, (key, start) in enumerate(keys)
    }


def _preserve_top_level_blocks(original: str, updated: str, keys: tuple[str, ...]) -> str:
    original_ranges = _top_level_block_ranges(original)
    updated_ranges = _top_level_block_ranges(updated)
    replacements: list[tuple[int, int, str]] = []
    for key in keys:
        original_range = original_ranges.get(key)
        updated_range = updated_ranges.get(key)
        if original_range is None or updated_range is None:
            continue
        original_start, original_end = original_range
        updated_start, updated_end = updated_range
        replacements.append((updated_start, updated_end, original[original_start:original_end]))
    for start, end, replacement in sorted(replacements, reverse=True):
        updated = f"{updated[:start]}{replacement}{updated[end:]}"
    return updated


def _write_round_trip_mapping(
    path: Path,
    payload: CommentedMap,
    *,
    preserve_top_level_keys: tuple[str, ...] = (),
) -> None:
    original = path.read_text(encoding="utf-8") if preserve_top_level_keys and path.exists() else ""
    yaml_rt = _round_trip_yaml()
    stream = io.StringIO()
    yaml_rt.dump(payload, stream)
    text = stream.getvalue()
    if original and preserve_top_level_keys:
        text = _preserve_top_level_blocks(original, text, preserve_top_level_keys)
    path.write_text(text, encoding="utf-8")


def _ensure_commented_map(parent: CommentedMap, key: str) -> CommentedMap:
    payload = parent.get(key)
    if isinstance(payload, CommentedMap):
        return payload
    replacement = CommentedMap()
    parent[key] = replacement
    return replacement


def _set_yaml_path(payload: CommentedMap, path: list[str], value: object) -> None:
    current = payload
    for key in path[:-1]:
        current = _ensure_commented_map(current, key)
    current[path[-1]] = value


def _set_top_level_key(payload: CommentedMap, key: str, value: object, *, after_key: str | None = None) -> None:
    if key in payload:
        payload[key] = value
        return
    if after_key and after_key in payload:
        index = list(payload.keys()).index(after_key) + 1
        payload.insert(index, key, value)
        return
    payload[key] = value


def _append_yaml_list_value(payload: CommentedMap, key: str, item: str) -> None:
    values = payload.get(key)
    if not isinstance(values, CommentedSeq):
        values = CommentedSeq()
        payload[key] = values
    if item not in [str(value) for value in values]:
        values.append(item)


def _clean_scalar(value: object) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    return "" if text.lower() in {"", "null", "~"} else text


def _clean_sha(value: object) -> str:
    text = _clean_scalar(value).lower()
    return text if re.fullmatch(r"[0-9a-f]{40}", text) else ""


def _task_id_is_safe(task: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", task))


def _append_unique(lines: list[Any], text: str) -> None:
    if text not in [str(line) for line in lines]:
        lines.append(text)


def _int_if_digits(value: str) -> int | str | None:
    if not value:
        return None
    return int(value) if value.isdigit() else value


def _is_closeout_task(task_id: str, task_payload: dict[str, Any]) -> bool:
    task_key = task_id.lower()
    title = str(task_payload.get("title") or "").lower()
    text = f"{task_key} {title}"
    return (
        "closeout-metadata" in text
        or "metadata closeout" in text
        or "closeout metadata" in text
        or task_key.endswith("-release-closeout")
        or "release closeout" in title
    )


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
    task_gate = collect_task_runtime_gate(args, repo_root, blockers, checks, warnings)
    runtime_gate_report = task_gate.report if task_gate is not None else None
    report = _plan_report("cockpit-plan", args, facts, checks, blockers, warnings, planned)
    if runtime_gate_report is not None:
        report["runtime_gate"] = runtime_gate_report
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
    vibe_task_key = "current_task" if isinstance(vibe_surface.get("current_task"), dict) else "task"
    vibe_task = vibe_surface.get(vibe_task_key)
    if not isinstance(vibe_task, dict):
        vibe_task = {}

    task_id = (
        _clean_scalar(getattr(args, "task", None))
        or _clean_scalar(manifest.get("canonical_task"))
        or _clean_scalar(github_current.get("id"))
        or _clean_scalar(vibe_task.get("speculoos_task"))
        or _clean_scalar(vibe_task.get("id"))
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
    project_item_unavailable = bool(getattr(args, "project_item_unavailable", False))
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
            "project_item_unavailable": "true" if project_item_unavailable else "false",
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
    if not project_item and not project_item_unavailable:
        blockers.append(
            "surface-sync --close-merged-task needs --project-item, recorded Project item, "
            "or --project-item-unavailable"
        )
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
            (
                "record explicit no-Project-item closeout evidence before clearing active task metadata"
                if project_item_unavailable and not project_item
                else "verify Project item status is Done before clearing active task metadata"
            ),
            "verify recorded issue is closed when an issue exists",
            "write repo-local idle state only when --apply is passed",
        ]
    )

    evidence_detail = f"PR {pr or 'unknown'} / Project {project_status or 'unknown'} / issue {issue_state or 'none'}"
    project_item_detail = project_item or ("unavailable by explicit flag" if project_item_unavailable else "missing")
    checks.extend(
        [
            _check("closeout_task_identity", "blocked" if not task_id else "passed", task_id or "missing"),
            _check("closeout_pr_merge_evidence", "blocked" if not pr or not merge_commit else "passed", merge_commit),
            _check(
                "closeout_project_item",
                "passed" if project_item or project_item_unavailable else "blocked",
                project_item_detail,
            ),
            _check("closeout_project_done", "passed" if project_status.lower() == "done" else "blocked", project_status or "missing"),
            _check("closeout_issue_closed", "passed" if not issue or issue_state.lower() == "closed" else "blocked", evidence_detail),
            _check("repo_metadata_write_boundary", "passed" if apply_changes else "planned", "explicit --apply" if apply_changes else "dry-run"),
        ]
    )

    if apply_changes and not blockers and task_path is not None:
        manifest_payload = _load_round_trip_mapping(manifest_path)
        _set_yaml_path(manifest_payload, ["canonical_task"], None)
        _set_top_level_key(manifest_payload, "current_task", None, after_key="gates")
        _set_yaml_path(manifest_payload, ["repository", "working_branch"], None)
        _set_yaml_path(manifest_payload, ["status", "phase"], "idle")
        _set_yaml_path(manifest_payload, ["status", "pret_a_coder"], "idle")
        _set_yaml_path(manifest_payload, ["status", "blocker_summary"], [])
        _set_yaml_path(manifest_payload, ["surfaces", "github_pull_request", "status"], "none-active")
        _set_yaml_path(manifest_payload, ["surfaces", "github_pull_request", "head_branch"], None)
        _write_round_trip_mapping(
            manifest_path,
            manifest_payload,
            preserve_top_level_keys=(
                "publication_policy",
                "release_policy",
                "review_policy",
                "actor_policy",
                "commit_identity",
                "validation",
                "lanes",
                "gates",
            ),
        )

        github_payload = _load_round_trip_mapping(github_path)
        _set_top_level_key(github_payload, "current_task", None)
        if _is_closeout_task(task_id, task_payload):
            last_closeout_payload = CommentedMap(
                [
                    ("id", task_id),
                    ("issue", int(issue) if issue.isdigit() else issue or None),
                    ("pull_request", int(pr) if pr.isdigit() else pr),
                    ("project_item", project_item or None),
                    ("issue_project_item", task_github.get("issue_project_item")),
                    ("pull_request_project_item", task_github.get("pull_request_project_item") or project_item or None),
                    ("branch", task_payload.get("branch")),
                    ("status", "Done"),
                ]
            )
            _set_top_level_key(github_payload, "last_closeout_task", last_closeout_payload, after_key="current_task")
        _set_top_level_key(github_payload, "pull_request", None, after_key="last_closeout_task")
        _write_round_trip_mapping(github_path, github_payload, preserve_top_level_keys=("notes",))

        vibe_payload = _load_round_trip_mapping(vibe_path)
        if isinstance(vibe_payload.get("current_task"), CommentedMap):
            current_task = vibe_payload["current_task"]
            current_task["id"] = None
            current_task["vibe_task_id"] = None
            for optional_key in ("speculoos_task", "command"):
                if optional_key in current_task:
                    current_task[optional_key] = None
            if "status" in current_task:
                current_task["status"] = "idle"
            if "task" in vibe_payload and isinstance(vibe_payload.get("task"), CommentedMap):
                stale_task = vibe_payload["task"]
                stale_task["status"] = "idle"
                for optional_key in ("id", "speculoos_task", "command"):
                    if optional_key in stale_task:
                        stale_task[optional_key] = None
        else:
            _set_yaml_path(vibe_payload, ["task", "status"], "idle")
            _set_yaml_path(vibe_payload, ["task", "id"], None)
            _set_yaml_path(vibe_payload, ["task", "speculoos_task"], None)
            _set_yaml_path(vibe_payload, ["task", "command"], None)
        _write_round_trip_mapping(vibe_path, vibe_payload, preserve_top_level_keys=("notes",))

        task_payload_rt = _load_round_trip_mapping(task_path)
        _set_yaml_path(task_payload_rt, ["status"], "merged")
        _set_yaml_path(task_payload_rt, ["github", "pull_request"], int(pr) if pr.isdigit() else pr)
        if issue:
            _set_yaml_path(task_payload_rt, ["github", "issue"], int(issue) if issue.isdigit() else issue)
        _set_yaml_path(task_payload_rt, ["github", "project_item"], project_item or task_github.get("project_item"))
        _set_yaml_path(
            task_payload_rt,
            ["github", "pull_request_project_item"],
            task_github.get("pull_request_project_item") or project_item or None,
        )
        _set_yaml_path(task_payload_rt, ["github", "project_status"], "Done")
        _set_yaml_path(task_payload_rt, ["github", "merge_commit"], merge_commit)
        if issue:
            _set_yaml_path(task_payload_rt, ["github", "issue_state"], "closed")
        _append_yaml_list_value(task_payload_rt, "evidence", f"PR #{pr} merged with merge commit {merge_commit}")
        if issue:
            _append_yaml_list_value(task_payload_rt, "evidence", f"issue #{issue} closed as completed")
        if project_item:
            _append_yaml_list_value(task_payload_rt, "evidence", f"Project item {project_item} moved to Done")
        else:
            _append_yaml_list_value(
                task_payload_rt,
                "evidence",
                "Project item unavailable; closeout recorded without ProjectV2 mutation",
            )
        _append_yaml_list_value(
            task_payload_rt,
            "evidence",
            "surface-sync --close-merged-task cleared repo-local active task metadata",
        )
        _write_round_trip_mapping(task_path, task_payload_rt)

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


def pr_sync_command(args: Namespace) -> int:
    status = collect_status(args.repo, args.base, args.repo_slug)
    facts = dict(status["facts"])
    blockers = list(status["blockers"])
    warnings = list(status["warnings"])
    checks: list[dict[str, str]] = []
    root = Path(status["repo"])

    task = _clean_scalar(getattr(args, "task", None))
    pr = _clean_scalar(getattr(args, "pr", None))
    branch_arg = _clean_scalar(getattr(args, "branch", None))
    head_sha = _clean_sha(getattr(args, "head_sha", None))
    project_item_arg = _clean_scalar(getattr(args, "project_item", None))
    project_status = _clean_scalar(getattr(args, "github_project_status", None))
    apply_changes = bool(getattr(args, "apply", False))
    dry_run_requested = bool(getattr(args, "dry_run", False))
    sync_project = bool(getattr(args, "sync_github_project", False))

    manifest_path = root / ".speculoos" / "manifest.yaml"
    github_path = root / ".speculoos" / "surfaces" / "github.yaml"
    task_path = root / ".speculoos" / "tasks" / f"{task}.yaml" if task and _task_id_is_safe(task) else None

    manifest = _read_yaml_mapping(manifest_path)
    github_surface = _read_yaml_mapping(github_path)
    github_current = github_surface.get("current_task")
    if not isinstance(github_current, dict):
        github_current = {}
    task_payload = _read_yaml_mapping(task_path) if task_path else {}
    task_github = task_payload.get("github")
    if not isinstance(task_github, dict):
        task_github = {}

    manifest_repository = manifest.get("repository")
    if not isinstance(manifest_repository, dict):
        manifest_repository = {}
    manifest_status = manifest.get("status")
    if not isinstance(manifest_status, dict):
        manifest_status = {}

    github_surface_report = load_github_surface(root)
    github_metadata = dict(github_surface_report.get("metadata", {}))
    project_number = str(
        getattr(args, "github_project_number", None) or github_metadata.get("project_number") or ""
    ).strip()
    broker_repo = broker_repo_alias(root, args.repo_slug, getattr(args, "broker_repo", None))
    broker_command = getattr(args, "broker_command", None) or "mergeguez"

    recorded_task_ids = [
        _clean_scalar(manifest.get("canonical_task")),
        _clean_scalar(github_current.get("id")),
    ]
    recorded_prs = [
        _clean_scalar(task_github.get("pull_request")),
        _clean_scalar(github_current.get("pull_request")),
    ]
    recorded_branches = [
        _clean_scalar(task_payload.get("branch")),
        _clean_scalar(manifest_repository.get("working_branch")),
        _clean_scalar(github_current.get("branch")),
    ]
    recorded_head_sha = (
        _clean_sha(task_github.get("head_sha"))
        or _clean_sha(github_current.get("head_sha"))
        or _clean_sha(task_payload.get("head_sha"))
    )
    branch = branch_arg or next((value for value in recorded_branches if value), "")
    project_item = (
        project_item_arg
        or _clean_scalar(github_current.get("project_item"))
        or _clean_scalar(github_current.get("pull_request_project_item"))
        or _clean_scalar(task_github.get("project_item"))
        or _clean_scalar(task_github.get("pull_request_project_item"))
    )
    sync_results: list[dict[str, Any]] = []

    facts.update(
        {
            "pr_sync_mode": "apply" if apply_changes else "dry-run",
            "task": task or "missing",
            "pull_request": pr or "missing",
            "branch": branch or "missing",
            "head_sha": head_sha or "none",
            "project_item": project_item or "missing",
            "github_project_number": project_number or "missing",
            "github_project_status": project_status or "none",
            "broker_command": broker_command,
            "broker_repo": broker_repo,
            "dry_run": "true" if dry_run_requested or not apply_changes else "false",
        }
    )

    if not task:
        blockers.append("pr-sync needs --task")
    elif not _task_id_is_safe(task):
        blockers.append("pr-sync got an unsafe task id")
    elif task_path is not None and not task_path.exists():
        blockers.append(f"missing task metadata: {task_path.relative_to(root)}")

    if not pr:
        blockers.append("pr-sync needs --pr")
    elif not pr.isdigit() or int(pr) <= 0:
        blockers.append("pr-sync needs a positive numeric --pr")
    if getattr(args, "head_sha", None) and not head_sha:
        blockers.append("pr-sync --head-sha must be a full 40-character hex SHA")
    if apply_changes and dry_run_requested:
        blockers.append("pr-sync cannot combine --apply and --dry-run")
    if apply_changes and not sync_project and not project_item:
        blockers.append("pr-sync --apply needs --project-item or --sync-github-project")

    for recorded_task in recorded_task_ids:
        if recorded_task and task and recorded_task != task:
            blockers.append(f"recorded active task {recorded_task} does not match --task {task}")
    for recorded_pr in recorded_prs:
        if recorded_pr and pr and recorded_pr != pr:
            blockers.append(f"recorded pull request {recorded_pr} does not match --pr {pr}")
    if branch_arg:
        for recorded_branch in recorded_branches:
            if recorded_branch and recorded_branch != branch_arg:
                blockers.append(f"recorded branch {recorded_branch} does not match --branch {branch_arg}")
    if recorded_head_sha and head_sha and recorded_head_sha != head_sha:
        blockers.append(f"recorded head SHA {recorded_head_sha} does not match --head-sha {head_sha}")

    if sync_project:
        if not project_number:
            blockers.append("pr-sync --sync-github-project needs a ProjectV2 number")
            checks.append(_check("github_project_number", "blocked", "missing"))
        else:
            checks.append(_check("github_project_number", "passed", project_number))

        if project_item:
            checks.append(_check("github_project_pr_sync", "passed", f"already recorded as {project_item}"))
        elif dry_run_requested or not apply_changes:
            checks.append(_check("github_project_pr_sync", "planned", "dry-run"))
        elif not blockers:
            result, error = add_project_content(
                broker_command=broker_command,
                broker_repo=broker_repo,
                content_kind="pr",
                project_number=project_number,
                content_number=pr,
                status=project_status or None,
            )
            if error:
                blockers.append(error)
                checks.append(_check("github_project_pr_sync", "blocked", error))
            else:
                sync_results.append({"kind": "pr", **result})
                project_item = _clean_scalar(result.get("item_id")) or project_item
                facts["project_item"] = project_item or "missing"
                checks.append(_check("github_project_pr_sync", "passed", project_item or "unknown"))

    if apply_changes and not project_item:
        blockers.append("pr-sync --apply did not obtain a GitHub Project item")

    changes = [
        {
            "path": ".speculoos/tasks/<task>.yaml",
            "action": "record_pr_metadata",
            "detail": "record PR number, Project item/status, branch, and optional head SHA",
        },
        {
            "path": ".speculoos/surfaces/github.yaml",
            "action": "sync_current_task_pr",
            "detail": "record current task PR and Project item readback",
        },
        {
            "path": ".speculoos/manifest.yaml",
            "action": "mark_pr_review_state",
            "detail": "keep canonical task active and mark pull request surface open",
        },
    ]
    planned = [
        "verify task, branch, PR number, Project item, and optional head SHA agree with recorded metadata",
        "optionally add the PR to GitHub Project through the host-side broker",
        "patch repo-local Speculoos metadata only when --apply is passed",
        "preserve long YAML policy/notes blocks during metadata writes",
    ]
    checks.extend(
        [
            _check("pr_sync_task_identity", "blocked" if not task else "passed", task or "missing"),
            _check("pr_sync_pr_identity", "blocked" if not pr else "passed", pr or "missing"),
            _check("pr_sync_branch_identity", "passed" if branch else "warning", branch or "not-recorded"),
            _check("pr_sync_head_identity", "passed" if not getattr(args, "head_sha", None) or head_sha else "blocked", head_sha or "not-supplied"),
            _check("repo_metadata_write_boundary", "passed" if apply_changes else "planned", "explicit --apply" if apply_changes else "dry-run"),
            _check(
                "credential_boundary",
                "passed",
                "dry-run; host-side broker not called"
                if not sync_results
                else "used host-side broker; no tokens in CLI output",
            ),
        ]
    )

    if apply_changes and not blockers and task_path is not None:
        task_payload_rt = _load_round_trip_mapping(task_path)
        _set_yaml_path(task_payload_rt, ["github", "pull_request"], _int_if_digits(pr))
        _set_yaml_path(task_payload_rt, ["github", "project_item"], project_item or None)
        _set_yaml_path(task_payload_rt, ["github", "pull_request_project_item"], project_item or None)
        if project_status:
            _set_yaml_path(task_payload_rt, ["github", "project_status"], project_status)
        if branch:
            _set_yaml_path(task_payload_rt, ["branch"], branch)
        if head_sha:
            _set_yaml_path(task_payload_rt, ["github", "head_sha"], head_sha)
        _append_yaml_list_value(task_payload_rt, "evidence", f"PR #{pr} opened for {task}")
        if project_item:
            _append_yaml_list_value(task_payload_rt, "evidence", f"PR #{pr} linked to Project item {project_item}")
        _write_round_trip_mapping(task_path, task_payload_rt)

        github_payload = _load_round_trip_mapping(github_path)
        current_task = _ensure_commented_map(github_payload, "current_task")
        current_task["id"] = task
        current_task["pull_request"] = _int_if_digits(pr)
        current_task["project_item"] = project_item or None
        current_task["pull_request_project_item"] = project_item or None
        if branch:
            current_task["branch"] = branch
        if project_status:
            current_task["status"] = project_status
            current_task["project_status"] = project_status
        if head_sha:
            current_task["head_sha"] = head_sha
        _set_top_level_key(github_payload, "pull_request", _int_if_digits(pr), after_key="last_closeout_task")
        _write_round_trip_mapping(github_path, github_payload, preserve_top_level_keys=("notes",))

        manifest_payload = _load_round_trip_mapping(manifest_path)
        _set_yaml_path(manifest_payload, ["canonical_task"], task)
        if branch:
            _set_yaml_path(manifest_payload, ["repository", "working_branch"], branch)
            _set_yaml_path(manifest_payload, ["surfaces", "github_pull_request", "head_branch"], branch)
        _set_yaml_path(manifest_payload, ["status", "phase"], "in_review")
        _set_yaml_path(manifest_payload, ["surfaces", "github_pull_request", "status"], "open")
        _write_round_trip_mapping(
            manifest_path,
            manifest_payload,
            preserve_top_level_keys=(
                "publication_policy",
                "release_policy",
                "review_policy",
                "actor_policy",
                "commit_identity",
                "validation",
                "lanes",
                "gates",
            ),
        )

    report = {
        "command": "pr-sync",
        "repo": status["repo"],
        "repo_slug": args.repo_slug,
        "task": task or None,
        "status": "blocked" if blockers else "synced" if apply_changes else "ok",
        "applied": bool(apply_changes and not blockers),
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
        "planned_actions": planned,
        "changes": changes,
        "sync_results": sync_results,
    }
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
    repo = Path(status["repo"])
    facts = dict(status["facts"])
    blockers = list(status["blockers"])
    warnings = list(status["warnings"])
    checks: list[dict[str, str]] = []
    if not args.release_tag:
        blockers.append("release-plan needs --release-tag")
    closeout_check, closeout_blockers = metadata_closeout_residue_gate(repo)
    checks.append(closeout_check)
    blockers.extend(closeout_blockers)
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
    checks.append(_check("release_plan", "blocked" if blockers else "planned", args.release_tag or "missing tag"))
    report = _plan_report("release-plan", args, facts, checks, blockers, warnings, planned)
    emit_report(report, args.json)
    return 1 if report["blockers"] else 0
