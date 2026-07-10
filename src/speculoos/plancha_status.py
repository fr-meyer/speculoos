"""Read-only local Vibe/Plancha surface status and task mapping."""

from __future__ import annotations

import json
import re
import sqlite3
import subprocess
import uuid
from argparse import Namespace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urljoin
from urllib.request import Request, urlopen

import yaml

from .reporting import emit_report

DEFAULT_VIBE_DB = Path.home() / ".local/share/vibe-kanban/db.v2.sqlite"
DEFAULT_SERVICE_URL = "http://127.0.0.1:40141"

CORE_TABLES = (
    "projects",
    "repos",
    "project_repos",
    "tasks",
    "workspaces",
    "sessions",
    "execution_processes",
)

EVIDENCE_TABLES = (
    "execution_process_logs",
    "execution_process_repo_states",
    "pull_requests",
    "merges",
)

MAPPING = {
    "plancha_project": "vibe.projects",
    "repository": "vibe.repos joined through vibe.project_repos",
    "task_status": "vibe.tasks.status",
    "worktree": "vibe.workspaces",
    "session": "vibe.sessions",
    "executor_run": "vibe.execution_processes",
    "run_logs": "vibe.execution_process_logs",
    "repo_state_evidence": "vibe.execution_process_repo_states",
    "pull_request_evidence": "vibe.pull_requests",
    "merge_evidence": "vibe.merges",
}

PLANCHA_TASK_STATUSES = ("todo", "inprogress", "inreview", "done", "cancelled")
PLANCHA_APPLY_STATUSES = ("todo", "inprogress", "inreview", "done", "cancelled")
TERMINAL_TASK_STATUSES = {"merged", "closed", "done", "cancelled"}
SELF_FINALIZING_CLOSEOUT_STATUSES = {"self_finalizing_closeout", "metadata_closeout"}
TERMINAL_PROJECT_STATUSES = {"done", "closed"}
YAML_NULLS = {"", "null", "~"}
SAFE_TASK_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def _repo_root(repo: Path) -> tuple[Path, str | None]:
    result = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--show-toplevel"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if result.returncode != 0:
        return repo.resolve(), result.stderr.strip() or "not a git repository"
    return Path(result.stdout.strip()).resolve(), None


def _git_text(repo: Path, *args: str) -> str | None:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if result.returncode != 0:
        return None
    return result.stdout.strip()


def _git_ref_exists(repo: Path, ref: str) -> bool:
    result = subprocess.run(
        ["git", "-C", str(repo), "show-ref", "--verify", "--quiet", ref],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    return result.returncode == 0


def _sqlite_readonly_uri(db_path: Path) -> str:
    return f"file:{quote(str(db_path.resolve()), safe='/:')}?mode=ro"


def _stable_uuid(kind: str, value: str) -> uuid.UUID:
    return uuid.uuid5(uuid.NAMESPACE_URL, f"speculoos:plancha:{kind}:{value}")


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _clean_metadata_scalar(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    cleaned = str(value).strip()
    if cleaned.lower() in YAML_NULLS:
        return None
    return cleaned


def _read_yaml_mapping(path: Path) -> dict[str, Any]:
    try:
        payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _as_mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _safe_task_id(task_id: str) -> str | None:
    return task_id if SAFE_TASK_ID.fullmatch(task_id) else None


def _uuid_text(value: Any) -> str:
    if isinstance(value, bytes):
        if len(value) == 16:
            return str(uuid.UUID(bytes=value))
        return value.hex()
    return str(value)


def _count_table(connection: sqlite3.Connection, table: str) -> int:
    cursor = connection.execute(f'SELECT COUNT(*) FROM "{table}"')
    return int(cursor.fetchone()[0])


def _status_counts(connection: sqlite3.Connection, project_id: bytes | None = None) -> dict[str, int]:
    if project_id is None:
        rows = connection.execute("SELECT status, COUNT(*) FROM tasks GROUP BY status ORDER BY status").fetchall()
    else:
        rows = connection.execute(
            "SELECT status, COUNT(*) FROM tasks WHERE project_id = ? GROUP BY status ORDER BY status",
            (project_id,),
        ).fetchall()
    return {str(status): int(count) for status, count in rows}


def _first_repo_match(connection: sqlite3.Connection, repo_path: str) -> dict[str, Any] | None:
    row = connection.execute(
        """
        SELECT
          p.id,
          p.name,
          r.id,
          r.path,
          r.name,
          r.default_target_branch
        FROM repos r
        JOIN project_repos pr ON pr.repo_id = r.id
        JOIN projects p ON p.id = pr.project_id
        WHERE r.path = ?
        ORDER BY p.updated_at DESC
        LIMIT 1
        """,
        (repo_path,),
    ).fetchone()
    if row is None:
        return None
    project_id, project_name, repo_id, matched_path, repo_name, default_target_branch = row
    return {
        "project_id": project_id,
        "project_name": project_name,
        "repo_id": repo_id,
        "repo_path": matched_path,
        "repo_name": repo_name,
        "default_target_branch": default_target_branch,
        "source": "repo_path",
    }


def _first_project_name_match(
    connection: sqlite3.Connection,
    project_name: str,
    repo_path: str | None = None,
) -> dict[str, Any] | None:
    if repo_path:
        row = connection.execute(
            """
            SELECT
              p.id,
              p.name,
              r.id,
              r.path,
              r.name,
              r.default_target_branch
            FROM projects p
            LEFT JOIN project_repos pr ON pr.project_id = p.id
            LEFT JOIN repos r ON r.id = pr.repo_id AND r.path = ?
            WHERE p.name = ?
            ORDER BY p.updated_at DESC
            LIMIT 1
            """,
            (repo_path, project_name),
        ).fetchone()
    else:
        row = connection.execute(
            """
            SELECT id, name, NULL, NULL, NULL, NULL
            FROM projects
            WHERE name = ?
            ORDER BY updated_at DESC
            LIMIT 1
            """,
            (project_name,),
        ).fetchone()
    if row is None:
        return None
    project_id, name, repo_id, matched_path, repo_name, default_target_branch = row
    return {
        "project_id": project_id,
        "project_name": name,
        "repo_id": repo_id,
        "repo_path": matched_path,
        "repo_name": repo_name,
        "default_target_branch": default_target_branch,
        "source": "project_name",
    }


def _count_for_project(connection: sqlite3.Connection, table: str, project_id: bytes) -> int:
    if table == "workspaces":
        query = """
            SELECT COUNT(*)
            FROM workspaces w
            JOIN tasks t ON t.id = w.task_id
            WHERE t.project_id = ?
        """
    elif table == "sessions":
        query = """
            SELECT COUNT(*)
            FROM sessions s
            JOIN workspaces w ON w.id = s.workspace_id
            JOIN tasks t ON t.id = w.task_id
            WHERE t.project_id = ?
        """
    elif table == "execution_processes":
        query = """
            SELECT COUNT(*)
            FROM execution_processes ep
            JOIN sessions s ON s.id = ep.session_id
            JOIN workspaces w ON w.id = s.workspace_id
            JOIN tasks t ON t.id = w.task_id
            WHERE t.project_id = ?
        """
    else:
        raise ValueError(f"unsupported project count table: {table}")
    return int(connection.execute(query, (project_id,)).fetchone()[0])


def _classify_body(content_type: str, body: bytes) -> str:
    lowered_type = content_type.lower()
    sample = body[:256].lstrip().lower()
    if "application/json" in lowered_type or sample.startswith(b"{") or sample.startswith(b"["):
        return "json"
    if "text/html" in lowered_type or sample.startswith(b"<!doctype html") or b"<html" in sample:
        return "spa_or_html"
    return "unknown"


def _probe_endpoint(base_url: str, path: str, timeout: float) -> dict[str, str]:
    target = urljoin(base_url.rstrip("/") + "/", path.lstrip("/"))
    request = Request(target, headers={"Accept": "application/json,text/html;q=0.9,*/*;q=0.1"})
    try:
        with urlopen(request, timeout=timeout) as response:
            content_type = response.headers.get("content-type", "")
            body = response.read(512)
            return {
                "status": str(response.status),
                "content_type": content_type,
                "kind": _classify_body(content_type, body),
            }
    except HTTPError as error:
        content_type = error.headers.get("content-type", "") if error.headers else ""
        body = error.read(512)
        return {
            "status": str(error.code),
            "content_type": content_type,
            "kind": _classify_body(content_type, body),
        }
    except (TimeoutError, URLError, OSError) as error:
        return {"status": "unreachable", "content_type": "", "kind": type(error).__name__}


def _probe_service(service_url: str, timeout: float = 2.0) -> tuple[dict[str, str], list[str], dict[str, str]]:
    facts: dict[str, str] = {"service_url": service_url}
    warnings: list[str] = []
    root = _probe_endpoint(service_url, "/", timeout)
    api = _probe_endpoint(service_url, "/api", timeout)
    for label, probe in (("root", root), ("api", api)):
        for key, value in probe.items():
            facts[f"http.{label}.{key}"] = value
    if root["status"] != "200":
        warnings.append(f"local Vibe HTTP root probe returned {root['status']}")
    if api["kind"] == "spa_or_html":
        warnings.append("local Vibe /api currently behaves like SPA/html fallback, not a stable JSON API")
    return facts, warnings, {"root": root["status"], "api_kind": api["kind"]}


def _load_task_metadata(repo_root: Path, task_id: str | None) -> dict[str, Any]:
    if not task_id:
        return {"exists": False, "path": None}
    safe_task_id = _safe_task_id(task_id)
    if safe_task_id is None:
        return {"exists": False, "path": None, "error": "unsafe task id"}
    path = repo_root / ".speculoos" / "tasks" / f"{safe_task_id}.yaml"
    if not path.exists():
        return {"exists": False, "path": str(path)}
    payload = _read_yaml_mapping(path)
    github = _as_mapping(payload.get("github"))
    return {
        "exists": True,
        "path": str(path),
        "id": _clean_metadata_scalar(payload.get("id")),
        "title": _clean_metadata_scalar(payload.get("title")),
        "status": _clean_metadata_scalar(payload.get("status")),
        "branch": _clean_metadata_scalar(payload.get("branch")),
        "base_branch": _clean_metadata_scalar(payload.get("base_branch")),
        "github_issue": _clean_metadata_scalar(github.get("issue")),
        "github_pull_request": _clean_metadata_scalar(github.get("pull_request")),
        "github_project_item": _clean_metadata_scalar(github.get("project_item"))
        or _clean_metadata_scalar(github.get("pull_request_project_item")),
        "github_project_status": _clean_metadata_scalar(github.get("project_status")),
        "github_merge_commit": _clean_metadata_scalar(github.get("merge_commit")),
    }


def _is_closeout_task(task_id: str | None, task: dict[str, Any]) -> bool:
    if not task_id:
        return False
    task_key = task_id.lower()
    task_title = str(task.get("title") or "").lower()
    text = f"{task_key} {task_title}"
    return (
        "closeout-metadata" in text
        or "metadata closeout" in text
        or "closeout metadata" in text
        or task_key.endswith("-release-closeout")
        or "release closeout" in task_title
    )


def _is_terminal_closeout_task(
    task_id: str | None,
    task: dict[str, Any],
    github_current: dict[str, Any],
    local_git: dict[str, Any] | None = None,
) -> bool:
    if not _is_closeout_task(task_id, task):
        return False
    status = (_clean_metadata_scalar(task.get("status")) or "").lower()
    task_project_status = (_clean_metadata_scalar(task.get("github_project_status")) or "").lower()
    current_status = (_clean_metadata_scalar(github_current.get("status")) or "").lower()
    current_project_status = (_clean_metadata_scalar(github_current.get("project_status")) or "").lower()
    local_git = local_git or {}
    return (
        status in TERMINAL_TASK_STATUSES
        or status in SELF_FINALIZING_CLOSEOUT_STATUSES
        or task_project_status in TERMINAL_PROJECT_STATUSES
        or current_status in TERMINAL_TASK_STATUSES
        or current_status in SELF_FINALIZING_CLOSEOUT_STATUSES
        or current_project_status in TERMINAL_PROJECT_STATUSES
        or bool(local_git.get("clean_base_without_recorded_branch"))
    )


def _is_terminal_task(task: dict[str, Any]) -> bool:
    status = str(task.get("status") or "").lower()
    project_status = str(task.get("github_project_status") or "").lower()
    return (
        status in TERMINAL_TASK_STATUSES
        or project_status in TERMINAL_PROJECT_STATUSES
        or bool(task.get("github_merge_commit"))
    )


def _pull_request_number(value: Any) -> int | None:
    cleaned = _clean_metadata_scalar(value)
    if not cleaned:
        return None
    if cleaned.isdigit():
        return int(cleaned)
    match = re.search(r"/pull/(\d+)(?:\D|$)", cleaned)
    if match:
        return int(match.group(1))
    return None


def _latest_completed_task(repo_root: Path, *, exclude_task_id: str | None = None) -> dict[str, Any] | None:
    tasks_dir = repo_root / ".speculoos" / "tasks"
    if not tasks_dir.exists():
        return None

    latest: tuple[tuple[int, str], dict[str, Any]] | None = None
    for path in tasks_dir.glob("*.yaml"):
        task_id = path.stem
        task = _load_task_metadata(repo_root, task_id)
        canonical_id = task.get("id") or task_id
        if canonical_id == exclude_task_id:
            continue
        if _is_closeout_task(canonical_id, task) or not _is_terminal_task(task):
            continue
        pull_request = task.get("github_pull_request")
        sort_key = (_pull_request_number(pull_request) or -1, str(canonical_id))
        candidate = {
            "id": canonical_id,
            "title": task.get("title"),
            "status": task.get("status"),
            "branch": task.get("branch"),
            "base_branch": task.get("base_branch"),
            "issue": task.get("github_issue"),
            "pull_request": pull_request,
            "project_item": task.get("github_project_item"),
            "project_status": task.get("github_project_status"),
            "merge_commit": task.get("github_merge_commit"),
            "source": "task_history",
        }
        if latest is None or sort_key > latest[0]:
            latest = (sort_key, candidate)
    return latest[1] if latest else None


def _latest_metadata_closeout_task(repo_root: Path, *, exclude_task_id: str | None = None) -> dict[str, Any] | None:
    tasks_dir = repo_root / ".speculoos" / "tasks"
    if not tasks_dir.exists():
        return None

    latest: tuple[tuple[int, str], dict[str, Any]] | None = None
    for path in tasks_dir.glob("*.yaml"):
        task_id = path.stem
        task = _load_task_metadata(repo_root, task_id)
        canonical_id = task.get("id") or task_id
        if canonical_id == exclude_task_id or not _is_closeout_task(canonical_id, task):
            continue
        status = str(task.get("status") or "").lower()
        project_status = str(task.get("github_project_status") or "").lower()
        if (
            status not in TERMINAL_TASK_STATUSES
            and status not in SELF_FINALIZING_CLOSEOUT_STATUSES
            and project_status not in TERMINAL_PROJECT_STATUSES
            and not task.get("github_merge_commit")
        ):
            continue
        readback = _closeout_task_readback(canonical_id, task, source="task_history")
        if not readback:
            continue
        pull_request = readback.get("pull_request")
        sort_key = (_pull_request_number(pull_request) or -1, str(canonical_id))
        if latest is None or sort_key > latest[0]:
            latest = (sort_key, readback)
    return latest[1] if latest else None


def _closeout_task_readback(
    task_id: str | None,
    task: dict[str, Any],
    surface: dict[str, Any] | None = None,
    *,
    source: str,
) -> dict[str, Any] | None:
    if not task_id:
        return None
    surface = surface or {}
    return {
        "id": task_id,
        "title": task.get("title") or _clean_metadata_scalar(surface.get("title")),
        "status": task.get("status") or _clean_metadata_scalar(surface.get("status")),
        "branch": task.get("branch") or _clean_metadata_scalar(surface.get("branch")),
        "base_branch": task.get("base_branch") or _clean_metadata_scalar(surface.get("base_branch")),
        "issue": task.get("github_issue") or _clean_metadata_scalar(surface.get("issue")),
        "pull_request": task.get("github_pull_request") or _clean_metadata_scalar(surface.get("pull_request")),
        "project_item": task.get("github_project_item")
        or _clean_metadata_scalar(surface.get("project_item"))
        or _clean_metadata_scalar(surface.get("pull_request_project_item")),
        "project_status": task.get("github_project_status") or _clean_metadata_scalar(surface.get("project_status")),
        "merge_commit": task.get("github_merge_commit") or _clean_metadata_scalar(surface.get("merge_commit")),
        "source": source,
    }


def _local_git_readback(repo_root: Path, *, base_branch: str | None, recorded_branch: str | None) -> dict[str, Any]:
    current_branch = _git_text(repo_root, "rev-parse", "--abbrev-ref", "HEAD") or ""
    dirty = bool(_git_text(repo_root, "status", "--porcelain"))
    local_ref_missing = False
    remote_ref_missing = False
    if recorded_branch:
        local_ref_missing = not _git_ref_exists(repo_root, f"refs/heads/{recorded_branch}")
        remote_ref_missing = not _git_ref_exists(repo_root, f"refs/remotes/origin/{recorded_branch}")
    return {
        "current_branch": current_branch or None,
        "base_branch": base_branch or None,
        "worktree_clean": not dirty,
        "recorded_branch": recorded_branch or None,
        "recorded_branch_local_missing": local_ref_missing,
        "recorded_branch_remote_missing": remote_ref_missing,
        "clean_base_without_recorded_branch": bool(
            recorded_branch
            and base_branch
            and current_branch == base_branch
            and not dirty
            and local_ref_missing
            and remote_ref_missing
        ),
    }


def _load_repo_readback(repo_root: Path) -> dict[str, Any]:
    manifest_path = repo_root / ".speculoos" / "manifest.yaml"
    github_path = repo_root / ".speculoos" / "surfaces" / "github.yaml"
    vibe_path = repo_root / ".speculoos" / "surfaces" / "vibe-kanban.yaml"

    manifest = _read_yaml_mapping(manifest_path)
    github_surface = _read_yaml_mapping(github_path)
    vibe_surface = _read_yaml_mapping(vibe_path)

    manifest_repository = _as_mapping(manifest.get("repository"))
    manifest_status = _as_mapping(manifest.get("status"))
    github_repository = _as_mapping(github_surface.get("repository"))
    github_project = _as_mapping(github_surface.get("project_v2") or github_surface.get("project"))
    github_current = _as_mapping(github_surface.get("current_task"))
    explicit_last_closeout = _as_mapping(
        github_surface.get("last_closeout_task") or manifest.get("last_closeout_task")
    )
    vibe_current = _as_mapping(vibe_surface.get("current_task") or vibe_surface.get("task"))

    manifest_task = _clean_metadata_scalar(manifest.get("canonical_task"))
    github_task = _clean_metadata_scalar(github_current.get("id"))
    vibe_speculoos_task = _clean_metadata_scalar(vibe_current.get("speculoos_task"))
    task_id = manifest_task or github_task or vibe_speculoos_task
    task = _load_task_metadata(repo_root, task_id)
    active_task_id = task_id
    active_task = task

    explicit_last_closeout_id = _clean_metadata_scalar(explicit_last_closeout.get("id"))
    explicit_last_closeout_task = _load_task_metadata(repo_root, explicit_last_closeout_id)
    last_closeout_task = _closeout_task_readback(
        explicit_last_closeout_id,
        explicit_last_closeout_task,
        explicit_last_closeout,
        source="last_closeout_task",
    )

    manifest_branch = _clean_metadata_scalar(manifest_repository.get("working_branch"))
    github_branch = _clean_metadata_scalar(github_current.get("branch"))
    recorded_branch = task.get("branch") or github_branch or manifest_branch
    local_git = _local_git_readback(
        repo_root,
        base_branch=task.get("base_branch") or _clean_metadata_scalar(manifest_repository.get("base_branch")),
        recorded_branch=recorded_branch,
    )

    if _is_terminal_closeout_task(task_id, task, github_current, local_git):
        last_closeout_task = last_closeout_task or _closeout_task_readback(
            task_id,
            task,
            github_current,
            source="demoted_current_task",
        )
        active_task_id = None
        active_task = {"exists": False, "path": None}

    last_metadata_closeout = _latest_metadata_closeout_task(repo_root, exclude_task_id=active_task_id)
    if last_closeout_task:
        last_metadata_closeout = last_metadata_closeout or last_closeout_task
    last_closeout_task = last_metadata_closeout

    inactive_closeout = bool(last_closeout_task and not active_task_id)
    last_completed_task = _latest_completed_task(repo_root, exclude_task_id=active_task_id)
    speculoos = {
        "task": active_task_id,
        "task_title": active_task.get("title"),
        "task_status": active_task.get("status"),
        "task_file": active_task.get("path"),
        "task_file_exists": active_task["exists"],
        "task_file_error": active_task.get("error"),
        "branch": active_task.get("branch") or (None if inactive_closeout else manifest_branch or github_branch),
        "base_branch": active_task.get("base_branch") or _clean_metadata_scalar(manifest_repository.get("base_branch")),
        "github_issue": active_task.get("github_issue") if active_task_id else None,
        "github_pull_request": active_task.get("github_pull_request") if active_task_id else None,
        "github_project_item": active_task.get("github_project_item") if active_task_id else None,
        "github_project_status": active_task.get("github_project_status") if active_task_id else None,
        "phase": _clean_metadata_scalar(manifest_status.get("phase")),
        "pret_a_coder": _clean_metadata_scalar(manifest_status.get("pret_a_coder")),
    }
    github = {
        "repository": _clean_metadata_scalar(github_repository.get("slug"))
        or _clean_metadata_scalar(github_surface.get("repository")),
        "project_number": _clean_metadata_scalar(github_project.get("number")),
        "current_task": github_task if active_task_id else None,
        "issue": (_clean_metadata_scalar(github_current.get("issue")) or active_task.get("github_issue"))
        if active_task_id
        else None,
        "pull_request": (_clean_metadata_scalar(github_current.get("pull_request")) or active_task.get("github_pull_request"))
        if active_task_id
        else None,
        "project_item": (_clean_metadata_scalar(github_current.get("project_item")) or active_task.get("github_project_item"))
        if active_task_id
        else None,
        "branch": (_clean_metadata_scalar(github_current.get("branch")) or active_task.get("branch"))
        if active_task_id
        else None,
        "current_task_status": _clean_metadata_scalar(github_current.get("status")) if active_task_id else None,
        "explicit_project_status": _clean_metadata_scalar(github_current.get("project_status")) if active_task_id else None,
        "project_status": (
            _clean_metadata_scalar(github_current.get("project_status"))
            or _clean_metadata_scalar(github_current.get("status"))
            or active_task.get("github_project_status")
        )
        if active_task_id
        else None,
    }
    vibe_metadata = {
        "surface_status": _clean_metadata_scalar(vibe_surface.get("status")),
        "speculoos_task": vibe_speculoos_task or _clean_metadata_scalar(vibe_current.get("id")),
        "vibe_task_id": _clean_metadata_scalar(vibe_current.get("vibe_task_id"))
        or _clean_metadata_scalar(vibe_current.get("id")),
        "task_status": _clean_metadata_scalar(vibe_current.get("status")),
    }
    if vibe_metadata["vibe_task_id"] == vibe_metadata["speculoos_task"]:
        vibe_metadata["vibe_task_id"] = None

    return {
        "speculoos": speculoos,
        "github": github,
        "last_closeout_task": last_closeout_task,
        "last_metadata_closeout": last_metadata_closeout,
        "last_completed_task": last_completed_task,
        "vibe_metadata": vibe_metadata,
        "local_git": local_git,
        "local_vibe": None,
        "drift": [],
        "operator_notes": [],
        "files": {
            "manifest": {"path": str(manifest_path), "exists": manifest_path.exists()},
            "github": {"path": str(github_path), "exists": github_path.exists()},
            "vibe": {"path": str(vibe_path), "exists": vibe_path.exists()},
        },
    }


def _description_field(description: str | None, label: str) -> str | None:
    if not description:
        return None
    match = re.search(rf"(?m)^{re.escape(label)}:\s*(.*?)\s*$", description)
    return _clean_metadata_scalar(match.group(1)) if match else None


def _task_row_to_readback(row: sqlite3.Row) -> dict[str, Any]:
    description = str(row["description"] or "")
    return {
        "id": _uuid_text(row["id"]),
        "title": str(row["title"] or ""),
        "status": str(row["status"] or ""),
        "created_at": str(row["created_at"] or ""),
        "updated_at": str(row["updated_at"] or ""),
        "description_task": _description_field(description, "Speculoos task"),
        "description_branch": _description_field(description, "Branch"),
        "description_issue": _description_field(description, "GitHub issue"),
        "description_pull_request": _description_field(description, "GitHub PR"),
        "description_project_item": _description_field(description, "GitHub Project item"),
    }


def _local_vibe_task_readback(
    connection: sqlite3.Connection,
    project_id: bytes,
    speculoos_task: str | None,
    vibe_task_id: str | None,
    title: str | None,
) -> dict[str, Any] | None:
    if vibe_task_id:
        try:
            parsed = uuid.UUID(vibe_task_id)
        except ValueError:
            parsed = None
        if parsed is not None:
            row = connection.execute(
                """
                SELECT id, title, description, status, created_at, updated_at
                FROM tasks
                WHERE project_id = ? AND id = ?
                LIMIT 1
                """,
                (project_id, parsed.bytes),
            ).fetchone()
            if row is not None:
                return _task_row_to_readback(row)

    if speculoos_task:
        row = connection.execute(
            """
            SELECT id, title, description, status, created_at, updated_at
            FROM tasks
            WHERE project_id = ? AND description LIKE ?
            ORDER BY updated_at DESC
            LIMIT 1
            """,
            (project_id, f"%Speculoos task: {speculoos_task}%"),
        ).fetchone()
        if row is not None:
            return _task_row_to_readback(row)

    if title:
        row = connection.execute(
            """
            SELECT id, title, description, status, created_at, updated_at
            FROM tasks
            WHERE project_id = ? AND title = ?
            ORDER BY updated_at DESC
            LIMIT 1
            """,
            (project_id, title),
        ).fetchone()
        if row is not None:
            return _task_row_to_readback(row)
    return None


def _add_fact(facts: dict[str, Any], key: str, value: Any) -> None:
    if value is not None:
        facts[key] = str(value)


def _add_readback_facts(facts: dict[str, Any], readback: dict[str, Any]) -> None:
    for section in ("speculoos", "github", "vibe_metadata", "local_git"):
        for key, value in readback.get(section, {}).items():
            if key in {"task_file", "task_file_exists"}:
                continue
            _add_fact(facts, f"readback.{section}.{key}", value)
    for key, value in (readback.get("last_closeout_task") or {}).items():
        _add_fact(facts, f"readback.last_closeout_task.{key}", value)
    for key, value in (readback.get("last_metadata_closeout") or {}).items():
        _add_fact(facts, f"readback.last_metadata_closeout.{key}", value)
    for key, value in (readback.get("last_completed_task") or {}).items():
        _add_fact(facts, f"readback.last_completed_task.{key}", value)
    local_task = readback.get("local_vibe") or {}
    for key in ("id", "title", "status", "description_task", "description_branch", "description_pull_request"):
        _add_fact(facts, f"readback.local_vibe.task.{key}", local_task.get(key))
    facts["readback.drift.count"] = str(len(readback.get("drift", [])))
    if readback.get("operator_notes"):
        facts["readback.operator_notes.count"] = str(len(readback.get("operator_notes") or []))


def _record_drift(
    *,
    readback: dict[str, Any],
    warnings: list[str],
    severity: str,
    code: str,
    detail: str,
) -> None:
    readback["drift"].append({"severity": severity, "code": code, "detail": detail})
    if severity in {"warning", "blocked"}:
        warnings.append(f"Plancha drift: {detail}")


def _compare_readback(readback: dict[str, Any], warnings: list[str]) -> None:
    speculoos = readback.get("speculoos", {})
    github = readback.get("github", {})
    vibe_metadata = readback.get("vibe_metadata", {})
    local_task = readback.get("local_vibe")

    task_id = speculoos.get("task")
    title = speculoos.get("task_title")
    branch = speculoos.get("branch") or github.get("branch")
    pull_request = github.get("pull_request")
    metadata_vibe_id = vibe_metadata.get("vibe_task_id")
    github_task = github.get("current_task")
    vibe_task = vibe_metadata.get("speculoos_task")
    task_file_pr = speculoos.get("github_pull_request")
    task_project_status = speculoos.get("github_project_status")
    github_project_status = github.get("project_status")
    explicit_github_project_status = github.get("explicit_project_status")

    if task_id and github_task and github_task != task_id:
        _record_drift(
            readback=readback,
            warnings=warnings,
            severity="warning",
            code="github_task_identity_mismatch",
            detail=f"GitHub current_task is {github_task}, but manifest canonical task is {task_id}",
        )
    if task_id and vibe_task and vibe_task != task_id:
        _record_drift(
            readback=readback,
            warnings=warnings,
            severity="warning",
            code="vibe_metadata_task_mismatch",
            detail=f"committed Vibe metadata points at {vibe_task}, but canonical task is {task_id}",
        )
    if task_file_pr and pull_request and task_file_pr != pull_request:
        _record_drift(
            readback=readback,
            warnings=warnings,
            severity="warning",
            code="github_surface_pr_mismatch",
            detail=f"task file PR differs from GitHub surface PR: {task_file_pr} != {pull_request}",
        )
    if task_project_status and explicit_github_project_status and task_project_status != explicit_github_project_status:
        _record_drift(
            readback=readback,
            warnings=warnings,
            severity="warning",
            code="github_project_status_mismatch",
            detail=(
                "task file Project status differs from GitHub surface Project status: "
                f"{task_project_status} != {explicit_github_project_status}"
            ),
        )
    if task_id:
        task_status = str(speculoos.get("task_status") or "").lower()
        task_file_project_status = str(task_project_status or "").lower()
        github_surface_project_status = str(github_project_status or "").lower()
        if (
            task_status in TERMINAL_TASK_STATUSES
            or task_file_project_status in TERMINAL_PROJECT_STATUSES
            or github_surface_project_status in TERMINAL_PROJECT_STATUSES
        ):
            _record_drift(
                readback=readback,
                warnings=warnings,
                severity="warning",
                code="terminal_task_still_active",
                detail=(
                    f"task {task_id} appears complete but is still active; "
                    "run surface-sync --close-merged-task with merge, Project, and issue evidence"
                ),
            )

    if task_id and not local_task:
        if metadata_vibe_id:
            _record_drift(
                readback=readback,
                warnings=warnings,
                severity="warning",
                code="missing_expected_local_vibe_task",
                detail=f"committed Vibe task id {metadata_vibe_id} was not found in the local Vibe database",
            )
            return
        readback.setdefault("operator_notes", []).append(
            "no local Vibe task row is recorded; this is OK for repos/tasks that intentionally use Speculoos and GitHub only"
        )
        return

    if not local_task:
        return

    local_id = local_task.get("id")
    local_description_task = local_task.get("description_task")
    if task_id and local_description_task and local_description_task != task_id:
        _record_drift(
            readback=readback,
            warnings=warnings,
            severity="warning",
            code="task_identity_mismatch",
            detail=f"local Vibe task describes {local_description_task}, but canonical task is {task_id}",
        )
    if title and local_task.get("title") and local_task["title"] != title:
        _record_drift(
            readback=readback,
            warnings=warnings,
            severity="warning",
            code="task_title_mismatch",
            detail=f"local Vibe task title differs from .speculoos task title: {local_task['title']} != {title}",
        )
    if branch and local_task.get("description_branch") and local_task["description_branch"] != branch:
        _record_drift(
            readback=readback,
            warnings=warnings,
            severity="warning",
            code="task_branch_mismatch",
            detail=f"local Vibe task branch differs from .speculoos/GitHub branch: {local_task['description_branch']} != {branch}",
        )
    if pull_request and local_task.get("description_pull_request") and local_task["description_pull_request"] != pull_request:
        _record_drift(
            readback=readback,
            warnings=warnings,
            severity="warning",
            code="github_pr_mismatch",
            detail=(
                "local Vibe task PR differs from .speculoos/GitHub PR: "
                f"{local_task['description_pull_request']} != {pull_request}"
            ),
        )
    if metadata_vibe_id and local_id and metadata_vibe_id != local_id:
        _record_drift(
            readback=readback,
            warnings=warnings,
            severity="warning",
            code="vibe_task_id_mismatch",
            detail=f"committed Vibe task id differs from local row: {metadata_vibe_id} != {local_id}",
        )
    if task_id and local_id and not metadata_vibe_id:
        _record_drift(
            readback=readback,
            warnings=warnings,
            severity="warning",
            code="metadata_missing_vibe_task_id",
            detail=(
                f"local Vibe task row {local_id} exists for {task_id}, "
                "but committed Vibe metadata has no vibe_task_id"
            ),
        )


def _operator_summary(
    readback: dict[str, Any],
    blockers: list[str],
    *,
    service_notes: list[str] | None = None,
) -> dict[str, Any]:
    speculoos = readback.get("speculoos", {})
    drift = readback.get("drift", [])
    active_task_id = speculoos.get("task")
    active_task = {
        "id": active_task_id,
        "title": speculoos.get("task_title"),
        "status": speculoos.get("task_status"),
        "branch": speculoos.get("branch"),
        "pull_request": readback.get("github", {}).get("pull_request"),
        "local_vibe_status": (readback.get("local_vibe") or {}).get("status"),
    }
    if not active_task_id:
        active_task = {key: None for key in active_task}

    drift_codes = [str(item.get("code") or "") for item in drift if item.get("code")]
    drift_severities = {str(item.get("severity") or "") for item in drift}
    if blockers or "blocked" in drift_severities:
        drift_status = "blocked"
    elif drift:
        drift_status = "warning"
    else:
        drift_status = "none"

    last_closeout = readback.get("last_metadata_closeout") or readback.get("last_closeout_task") or {}
    last_completed = readback.get("last_completed_task") or {}
    if blockers:
        safe_next_action = "resolve blockers before using Plancha for the next operation"
    elif drift:
        if "terminal_task_still_active" in drift_codes:
            safe_next_action = "run surface-sync --close-merged-task with merge, Project, and issue evidence"
        elif "missing_expected_local_vibe_task" in drift_codes:
            safe_next_action = "recreate the committed local Vibe row or clear the stale vibe_task_id before continuing"
        elif drift_codes == ["metadata_missing_vibe_task_id"]:
            safe_next_action = "local Vibe row exists but is private; commit its id only if this task intentionally tracks local Vibe"
        else:
            safe_next_action = "inspect Plancha drift and sync repo metadata before continuing"
    elif active_task_id:
        safe_next_action = "continue the active task; local Vibe row is optional unless this task explicitly uses Plancha apply"
    elif last_completed.get("id"):
        safe_next_action = f"no active task; last completed task is {last_completed.get('id')}; safe to start the next task"
    elif last_closeout.get("id"):
        safe_next_action = f"no active task; last metadata closeout is {last_closeout.get('id')}; safe to start the next task"
    else:
        safe_next_action = "no active task; safe to start the next task"

    return {
        "active_task": active_task,
        "last_completed_task": last_completed or None,
        "last_closeout_task": last_closeout or None,
        "last_metadata_closeout": last_closeout or None,
        "stale_surface": {
            "stale": bool(drift),
            "codes": drift_codes,
        },
        "drift": {
            "count": len(drift),
            "status": drift_status,
            "codes": drift_codes,
        },
        "safe_next_action": safe_next_action,
        "notes": [*(readback.get("operator_notes") or []), *(service_notes or [])],
    }


def _emit_plancha_status_report(report: dict[str, Any], *, operator_only: bool = False) -> None:
    operator = report.get("operator") or {}
    active_task = operator.get("active_task") or {}
    last_completed = operator.get("last_completed_task") or {}
    last_closeout = operator.get("last_metadata_closeout") or operator.get("last_closeout_task") or {}
    drift = operator.get("drift") or {}
    stale = operator.get("stale_surface") or {}
    print(f"operator.active_task: {active_task.get('id') or 'none'}")
    if active_task.get("title"):
        print(f"operator.active_title: {active_task['title']}")
    if active_task.get("status"):
        print(f"operator.active_status: {active_task['status']}")
    if last_completed.get("id"):
        print(f"operator.last_completed_task: {last_completed['id']}")
    if last_closeout.get("id"):
        print(f"operator.last_metadata_closeout: {last_closeout['id']}")
    print(f"operator.stale_surface: {'yes' if stale.get('stale') else 'no'}")
    print(f"operator.drift: {drift.get('status', 'unknown')} ({drift.get('count', 0)})")
    print(f"operator.safe_next_action: {operator.get('safe_next_action') or 'unknown'}")
    for note in operator.get("notes") or []:
        print(f"operator.note: {note}")
    if operator_only:
        return
    emit_report(report, json_output=False)


def collect_plancha_status(
    repo: str | Path = ".",
    base: str = "dev",
    repo_slug: str | None = None,
    db_path: str | Path | None = None,
    repo_path: str | Path | None = None,
    project_name: str | None = None,
    service_url: str = DEFAULT_SERVICE_URL,
    probe_service: bool = True,
) -> dict[str, Any]:
    requested_repo = Path(repo)
    root, repo_error = _repo_root(requested_repo)
    selected_repo_path = str(Path(repo_path).resolve()) if repo_path else str(root)
    selected_db = Path(db_path).expanduser() if db_path else DEFAULT_VIBE_DB

    facts: dict[str, Any] = {
        "repo": str(requested_repo),
        "repo_root": str(root),
        "base_branch": base,
        "vibe_db_path": str(selected_db),
        "vibe_db_exists": str(selected_db.exists()).lower(),
        "target_repo_path": selected_repo_path,
        "write_mode": "read-only",
    }
    if repo_slug:
        facts["repo_slug"] = repo_slug
    if project_name:
        facts["project_name_filter"] = project_name

    readback = _load_repo_readback(root)
    warnings: list[str] = []
    blockers: list[str] = []
    checks: list[dict[str, str]] = []
    service_warnings: list[str] = []
    service_check: dict[str, str] | None = None

    if repo_error:
        blockers.append(repo_error)
        checks.append(_check("repo_root", "blocked", repo_error))
    else:
        checks.append(_check("repo_root", "passed", str(root)))

    if probe_service:
        service_facts, service_warnings, service_probe = _probe_service(service_url)
        facts.update(service_facts)
        service_status = "passed" if service_probe["root"] == "200" else "warning"
        service_check = _check("service_probe", service_status, f"/api={service_probe['api_kind']}")
        checks.append(service_check)
    else:
        checks.append(_check("service_probe", "skipped", "disabled by --no-service-probe"))

    if not selected_db.exists():
        warnings.extend(service_warnings)
        blockers.append(f"Vibe SQLite database not found: {selected_db}")
        checks.append(_check("vibe_db_read_only", "blocked", "database missing"))
        _add_readback_facts(facts, readback)
        operator = _operator_summary(readback, blockers)
        return {
            "command": "plancha-status",
            "repo": str(root),
            "repo_slug": repo_slug,
            "status": "blocked",
            "facts": facts,
            "operator": operator,
            "mapping": MAPPING,
            "readback": readback,
            "checks": checks,
            "warnings": warnings,
            "blockers": blockers,
        }

    try:
        connection = sqlite3.connect(_sqlite_readonly_uri(selected_db), uri=True)
    except sqlite3.Error as error:
        warnings.extend(service_warnings)
        blockers.append(f"failed to open Vibe SQLite database read-only: {error}")
        checks.append(_check("vibe_db_read_only", "blocked", str(error)))
        _add_readback_facts(facts, readback)
        operator = _operator_summary(readback, blockers)
        return {
            "command": "plancha-status",
            "repo": str(root),
            "repo_slug": repo_slug,
            "status": "blocked",
            "facts": facts,
            "operator": operator,
            "mapping": MAPPING,
            "readback": readback,
            "checks": checks,
            "warnings": warnings,
            "blockers": blockers,
        }

    sqlite_readback_healthy = False
    with connection:
        connection.row_factory = sqlite3.Row
        checks.append(_check("vibe_db_read_only", "passed", "SQLite URI mode=ro"))
        tables = {
            row["name"]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
            ).fetchall()
        }
        missing_core = [table for table in CORE_TABLES if table not in tables]
        if missing_core:
            detail = ", ".join(missing_core)
            blockers.append(f"Vibe SQLite schema is missing core table(s): {detail}")
            checks.append(_check("vibe_schema", "blocked", detail))
        else:
            checks.append(_check("vibe_schema", "passed", "core Plancha tables present"))

        facts["table_count"] = str(len(tables))
        for table in (*CORE_TABLES, *EVIDENCE_TABLES):
            if table in tables:
                facts[f"count.{table}"] = str(_count_table(connection, table))

        if "tasks" in tables:
            for status, count in _status_counts(connection).items():
                facts[f"tasks.status.{status}"] = str(count)

        selected = None
        if not missing_core:
            selected = _first_project_name_match(connection, project_name, selected_repo_path) if project_name else None
            if selected is None:
                selected = _first_repo_match(connection, selected_repo_path)

        if selected is None:
            warnings.append("no local Vibe project/repo mapping matched this repository")
            checks.append(_check("repo_mapping", "warning", "no matching row in repos/project_repos"))
        else:
            project_id = selected["project_id"]
            facts["selected.project_id"] = project_id.hex() if isinstance(project_id, bytes) else str(project_id)
            facts["selected.project_name"] = str(selected["project_name"])
            facts["selected.source"] = str(selected["source"])
            if selected.get("repo_id") is not None:
                repo_id = selected["repo_id"]
                facts["selected.repo_id"] = repo_id.hex() if isinstance(repo_id, bytes) else str(repo_id)
            if selected.get("repo_path"):
                facts["selected.repo_path"] = str(selected["repo_path"])
            if selected.get("repo_name"):
                facts["selected.repo_name"] = str(selected["repo_name"])
            if selected.get("default_target_branch"):
                facts["selected.default_target_branch"] = str(selected["default_target_branch"])
            for status, count in _status_counts(connection, project_id).items():
                facts[f"selected.tasks.status.{status}"] = str(count)
            facts["selected.count.workspaces"] = str(_count_for_project(connection, "workspaces", project_id))
            facts["selected.count.sessions"] = str(_count_for_project(connection, "sessions", project_id))
            facts["selected.count.execution_processes"] = str(
                _count_for_project(connection, "execution_processes", project_id)
            )
            local_task = _local_vibe_task_readback(
                connection,
                project_id,
                readback["speculoos"].get("task"),
                readback["vibe_metadata"].get("vibe_task_id"),
                readback["speculoos"].get("task_title"),
            )
            readback["local_vibe"] = local_task
            _compare_readback(readback, warnings)
            checks.append(_check("repo_mapping", "passed", f"matched by {selected['source']}"))
            sqlite_readback_healthy = True

    service_notes: list[str] = []
    if service_warnings:
        if sqlite_readback_healthy and service_check is not None:
            service_check["status"] = "info"
            service_check["detail"] = f"{service_check.get('detail', '')}; SQLite readback healthy"
            service_notes.extend(service_warnings)
        else:
            warnings.extend(service_warnings)
    _add_readback_facts(facts, readback)
    checks.append(_check("readback", "passed", "Speculoos/GitHub/Vibe metadata compared with local Vibe row"))
    checks.append(_check("write_boundary", "passed", "no Vibe/GitHub/repo writes performed"))
    operator = _operator_summary(readback, blockers, service_notes=service_notes)
    return {
        "command": "plancha-status",
        "repo": str(root),
        "repo_slug": repo_slug,
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "operator": operator,
        "mapping": MAPPING,
        "readback": readback,
        "checks": checks,
        "warnings": warnings,
        "blockers": blockers,
    }


def _clean_optional(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = str(value).strip()
    return cleaned or None


def _description_for_task(
    task_id: str,
    summary: str | None,
    branch: str | None,
    issue: str | None,
    pr: str | None,
    project_item: str | None,
) -> str:
    lines = [f"Speculoos task: {task_id}"]
    if summary:
        lines.append("")
        lines.append(summary)
    facts = []
    if branch:
        facts.append(f"Branch: {branch}")
    if issue:
        facts.append(f"GitHub issue: {issue}")
    if pr:
        facts.append(f"GitHub PR: {pr}")
    if project_item:
        facts.append(f"GitHub Project item: {project_item}")
    if facts:
        lines.append("")
        lines.extend(facts)
    lines.append("")
    lines.append("Local Vibe/Plancha row is a cockpit mirror; committed .speculoos metadata remains canonical.")
    return "\n".join(lines)


def _planned_task_actions(
    facts: dict[str, Any],
    title: str,
    status: str,
    branch: str | None,
    vibe_task: str | None,
) -> list[dict[str, str]]:
    selected_project = facts.get("selected.project_name")
    selected_repo = facts.get("selected.repo_path")
    actions: list[dict[str, str]] = []

    if selected_project:
        actions.append(
            {
                "surface": "vibe.projects",
                "action": "reuse",
                "detail": f"reuse local project {selected_project}",
            }
        )
    else:
        actions.append(
            {
                "surface": "vibe.projects",
                "action": "create_or_select",
                "detail": "choose a local Plancha/Vibe project for this repository",
            }
        )

    if selected_repo:
        actions.append(
            {
                "surface": "vibe.repos/project_repos",
                "action": "reuse",
                "detail": f"reuse repository mapping {selected_repo}",
            }
        )
    else:
        actions.append(
            {
                "surface": "vibe.repos/project_repos",
                "action": "create_or_link",
                "detail": "link the current repo root to the chosen local project",
            }
        )

    task_action = "update" if vibe_task else "create_or_update"
    task_detail = (
        f"update local task '{title}' with status {status}"
        if vibe_task
        else f"create or update local task '{title}' with status {status}"
    )
    actions.append(
        {
            "surface": "vibe.tasks",
            "action": task_action,
            "detail": task_detail,
        }
    )
    actions.append(
        {
            "surface": "vibe.workspaces",
            "action": "optional_create",
            "detail": f"create a local workspace only when launching work on {branch or 'the planned branch'}",
        }
    )
    actions.append(
        {
            "surface": ".speculoos/surfaces/vibe-kanban.yaml",
            "action": "record_after_apply",
            "detail": "record returned Vibe task/workspace ids after an explicit write adapter succeeds",
        }
    )
    return actions


def _ensure_plancha_project(connection: sqlite3.Connection, project_name: str) -> tuple[uuid.UUID, str]:
    row = connection.execute("SELECT id FROM projects WHERE name = ? LIMIT 1", (project_name,)).fetchone()
    if row is not None:
        return uuid.UUID(bytes=row[0]), "reused"

    now = _utc_now()
    project_id = _stable_uuid("project", project_name)
    connection.execute(
        """
        INSERT INTO projects (id, name, created_at, updated_at, default_agent_working_dir)
        VALUES (?, ?, ?, ?, ?)
        """,
        (project_id.bytes, project_name, now, now, ""),
    )
    return project_id, "created"


def _ensure_plancha_repo(
    connection: sqlite3.Connection,
    repo_root: str,
    repo_name: str,
    default_branch: str,
) -> tuple[uuid.UUID, str]:
    row = connection.execute("SELECT id FROM repos WHERE path = ? LIMIT 1", (repo_root,)).fetchone()
    now = _utc_now()
    if row is not None:
        repo_id = uuid.UUID(bytes=row[0])
        connection.execute(
            """
            UPDATE repos
            SET name = ?, display_name = ?, default_target_branch = ?, updated_at = ?
            WHERE id = ?
            """,
            (repo_name, repo_name, default_branch, now, repo_id.bytes),
        )
        return repo_id, "reused"

    repo_id = _stable_uuid("repo", repo_root)
    connection.execute(
        """
        INSERT INTO repos (
            id,
            path,
            name,
            display_name,
            created_at,
            updated_at,
            default_target_branch
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (repo_id.bytes, repo_root, repo_name, repo_name, now, now, default_branch),
    )
    return repo_id, "created"


def _ensure_plancha_project_repo(
    connection: sqlite3.Connection,
    project_id: uuid.UUID,
    repo_id: uuid.UUID,
) -> tuple[uuid.UUID, str]:
    row = connection.execute(
        "SELECT id FROM project_repos WHERE project_id = ? AND repo_id = ? LIMIT 1",
        (project_id.bytes, repo_id.bytes),
    ).fetchone()
    if row is not None:
        return uuid.UUID(bytes=row[0]), "reused"

    link_id = _stable_uuid("project_repo", f"{project_id}:{repo_id}")
    connection.execute(
        "INSERT INTO project_repos (id, project_id, repo_id) VALUES (?, ?, ?)",
        (link_id.bytes, project_id.bytes, repo_id.bytes),
    )
    return link_id, "created"


def _find_existing_task(
    connection: sqlite3.Connection,
    project_id: uuid.UUID,
    title: str,
    task_id: str,
    vibe_task: str | None,
) -> bytes | None:
    if vibe_task:
        try:
            parsed_id = uuid.UUID(vibe_task)
        except ValueError:
            return None
        row = connection.execute(
            "SELECT id FROM tasks WHERE project_id = ? AND id = ? LIMIT 1",
            (project_id.bytes, parsed_id.bytes),
        ).fetchone()
        if row is not None:
            return row[0]

    row = connection.execute(
        "SELECT id FROM tasks WHERE project_id = ? AND title = ? LIMIT 1",
        (project_id.bytes, title),
    ).fetchone()
    if row is not None:
        return row[0]

    row = connection.execute(
        "SELECT id FROM tasks WHERE project_id = ? AND description LIKE ? LIMIT 1",
        (project_id.bytes, f"%Speculoos task: {task_id}%"),
    ).fetchone()
    if row is not None:
        return row[0]
    return None


def _ensure_plancha_task(
    connection: sqlite3.Connection,
    project_id: uuid.UUID,
    task_id: str,
    title: str,
    description: str,
    status: str,
    vibe_task: str | None,
) -> tuple[uuid.UUID, str]:
    existing_id = _find_existing_task(connection, project_id, title, task_id, vibe_task)
    now = _utc_now()
    if existing_id is not None:
        task_uuid = uuid.UUID(bytes=existing_id)
        connection.execute(
            """
            UPDATE tasks
            SET title = ?, description = ?, status = ?, updated_at = ?
            WHERE id = ?
            """,
            (title, description, status, now, task_uuid.bytes),
        )
        return task_uuid, "updated"

    task_uuid = _stable_uuid("task", f"{project_id}:{task_id}:{title}")
    connection.execute(
        """
        INSERT INTO tasks (
            id,
            project_id,
            title,
            description,
            status,
            created_at,
            updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (task_uuid.bytes, project_id.bytes, title, description, status, now, now),
    )
    return task_uuid, "created"


def collect_plancha_task_plan(
    repo: str | Path = ".",
    base: str = "dev",
    repo_slug: str | None = None,
    db_path: str | Path | None = None,
    repo_path: str | Path | None = None,
    project_name: str | None = None,
    service_url: str = DEFAULT_SERVICE_URL,
    probe_service: bool = True,
    task: str | None = None,
    title: str | None = None,
    summary: str | None = None,
    branch: str | None = None,
    status: str = "todo",
    issue: str | None = None,
    pr: str | None = None,
    project_item: str | None = None,
    vibe_task: str | None = None,
) -> dict[str, Any]:
    status_report = collect_plancha_status(
        repo=repo,
        base=base,
        repo_slug=repo_slug,
        db_path=db_path,
        repo_path=repo_path,
        project_name=project_name,
        service_url=service_url,
        probe_service=probe_service,
    )
    facts = dict(status_report["facts"])
    warnings = list(status_report["warnings"])
    blockers = list(status_report["blockers"])
    checks = list(status_report["checks"])

    task_id = str(task or "").strip()
    task_title = str(title or "").strip()
    task_summary = _clean_optional(summary)
    task_branch = _clean_optional(branch)
    normalized_status = str(status or "").strip().lower()
    task_issue = _clean_optional(issue)
    task_pr = _clean_optional(pr)
    task_project_item = _clean_optional(project_item)
    task_vibe_id = _clean_optional(vibe_task)

    facts.update(
        {
            "write_mode": "dry-run",
            "plancha_role": "local mirror and cockpit launch surface",
            "source_of_truth": "committed .speculoos metadata plus brokered GitHub evidence",
            "task": task_id or "missing",
            "task_status": normalized_status or "missing",
        }
    )
    if task_branch:
        facts["task_branch"] = task_branch
    if task_vibe_id:
        facts["vibe_task"] = task_vibe_id

    if not task_id:
        blockers.append("missing --task")
    if not task_title:
        blockers.append("missing --title")
    if normalized_status not in PLANCHA_TASK_STATUSES:
        blockers.append(f"--status must be one of: {', '.join(PLANCHA_TASK_STATUSES)}")
    if not task_vibe_id:
        warnings.append("no Vibe task id recorded yet; the first explicit write would create one")

    checks.extend(
        [
            _check("task_identity", "passed" if task_id else "blocked", task_id or "missing"),
            _check("task_title", "passed" if task_title else "blocked", task_title or "missing"),
            _check(
                "task_status",
                "passed" if normalized_status in PLANCHA_TASK_STATUSES else "blocked",
                normalized_status or "missing",
            ),
            _check("task_write_boundary", "passed", "dry-run only; no Vibe/GitHub/repo writes performed"),
            _check("authority_boundary", "passed", "Vibe is not the source of truth for Speculoos tasks"),
        ]
    )

    plancha_task = {
        "task": task_id,
        "title": task_title,
        "summary": task_summary,
        "status": normalized_status,
        "branch": task_branch,
        "issue": task_issue,
        "pull_request": task_pr,
        "project_item": task_project_item,
        "vibe_task": task_vibe_id,
        "repo_root": status_report["repo"],
        "repo_slug": repo_slug,
        "source_of_truth": facts["source_of_truth"],
        "write_mode": "dry-run",
    }

    return {
        "command": "plancha-task",
        "repo": status_report["repo"],
        "repo_slug": repo_slug,
        "task": task_id,
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "mapping": MAPPING,
        "plancha_task": plancha_task,
        "planned_actions": _planned_task_actions(facts, task_title, normalized_status, task_branch, task_vibe_id),
        "checks": checks,
        "warnings": warnings,
        "blockers": blockers,
    }


def collect_plancha_apply(
    repo: str | Path = ".",
    base: str = "dev",
    repo_slug: str | None = None,
    db_path: str | Path | None = None,
    repo_path: str | Path | None = None,
    project_name: str | None = None,
    service_url: str = DEFAULT_SERVICE_URL,
    probe_service: bool = True,
    task: str | None = None,
    title: str | None = None,
    summary: str | None = None,
    branch: str | None = None,
    status: str = "todo",
    issue: str | None = None,
    pr: str | None = None,
    project_item: str | None = None,
    vibe_task: str | None = None,
    apply: bool = False,
) -> dict[str, Any]:
    plan = collect_plancha_task_plan(
        repo=repo,
        base=base,
        repo_slug=repo_slug,
        db_path=db_path,
        repo_path=repo_path,
        project_name=project_name,
        service_url=service_url,
        probe_service=probe_service,
        task=task,
        title=title,
        summary=summary,
        branch=branch,
        status=status,
        issue=issue,
        pr=pr,
        project_item=project_item,
        vibe_task=vibe_task,
    )
    facts = dict(plan["facts"])
    warnings = list(plan["warnings"])
    blockers = list(plan["blockers"])
    checks = list(plan["checks"])
    task_report = dict(plan["plancha_task"])
    normalized_status = task_report["status"]

    facts["write_mode"] = "apply" if apply else "dry-run"
    if normalized_status not in PLANCHA_APPLY_STATUSES:
        blockers.append(f"--status must be one of: {', '.join(PLANCHA_APPLY_STATUSES)}")

    selected_db = Path(db_path).expanduser() if db_path else DEFAULT_VIBE_DB
    if not apply:
        checks.append(_check("apply_service_probe", "skipped", "not required for dry-run"))
    elif apply and probe_service and facts.get("http.root.status") != "200":
        blockers.append("local Vibe HTTP service probe must pass before --apply")
        checks.append(_check("apply_service_probe", "blocked", str(facts.get("http.root.status", "unknown"))))
    elif apply and probe_service:
        checks.append(_check("apply_service_probe", "passed", "local Vibe HTTP root returned 200"))
    else:
        checks.append(_check("apply_service_probe", "skipped", "disabled by --no-service-probe"))

    if not apply:
        checks.append(_check("apply_boundary", "planned", "pass --apply to write local Vibe rows"))
        return {
            "command": "plancha-apply",
            "repo": plan["repo"],
            "repo_slug": repo_slug,
            "task": plan["task"],
            "status": "blocked" if blockers else "ok",
            "facts": facts,
            "mapping": MAPPING,
            "plancha_task": task_report,
            "planned_actions": plan["planned_actions"],
            "applied": False,
            "changes": [],
            "checks": checks,
            "warnings": warnings,
            "blockers": blockers,
        }

    if blockers:
        checks.append(_check("apply_boundary", "blocked", "not writing because blockers are present"))
        return {
            "command": "plancha-apply",
            "repo": plan["repo"],
            "repo_slug": repo_slug,
            "task": plan["task"],
            "status": "blocked",
            "facts": facts,
            "mapping": MAPPING,
            "plancha_task": task_report,
            "planned_actions": plan["planned_actions"],
            "applied": False,
            "changes": [],
            "checks": checks,
            "warnings": warnings,
            "blockers": blockers,
        }

    repo_root = str(Path(str(facts["target_repo_path"])).resolve())
    repo_name = Path(repo_root).name
    local_project_name = project_name or str(facts.get("selected.project_name") or repo_name)
    description = _description_for_task(
        task_id=task_report["task"],
        summary=task_report["summary"],
        branch=task_report["branch"],
        issue=task_report["issue"],
        pr=task_report["pull_request"],
        project_item=task_report["project_item"],
    )

    changes: list[dict[str, str]] = []
    try:
        connection = sqlite3.connect(selected_db)
    except sqlite3.Error as error:
        blockers.append(f"failed to open Vibe SQLite database for writing: {error}")
        checks.append(_check("vibe_db_write", "blocked", str(error)))
        return {
            "command": "plancha-apply",
            "repo": plan["repo"],
            "repo_slug": repo_slug,
            "task": plan["task"],
            "status": "blocked",
            "facts": facts,
            "mapping": MAPPING,
            "plancha_task": task_report,
            "planned_actions": plan["planned_actions"],
            "applied": False,
            "changes": changes,
            "checks": checks,
            "warnings": warnings,
            "blockers": blockers,
        }

    try:
        with connection:
            project_id, project_action = _ensure_plancha_project(connection, local_project_name)
            repo_id, repo_action = _ensure_plancha_repo(connection, repo_root, repo_name, base)
            link_id, link_action = _ensure_plancha_project_repo(connection, project_id, repo_id)
            task_id, task_action = _ensure_plancha_task(
                connection,
                project_id,
                task_report["task"],
                task_report["title"],
                description,
                normalized_status,
                task_report["vibe_task"],
            )
    except sqlite3.Error as error:
        blockers.append(f"failed to apply local Vibe rows: {error}")
        checks.append(_check("vibe_db_write", "blocked", str(error)))
        return {
            "command": "plancha-apply",
            "repo": plan["repo"],
            "repo_slug": repo_slug,
            "task": plan["task"],
            "status": "blocked",
            "facts": facts,
            "mapping": MAPPING,
            "plancha_task": task_report,
            "planned_actions": plan["planned_actions"],
            "applied": False,
            "changes": changes,
            "checks": checks,
            "warnings": warnings,
            "blockers": blockers,
        }
    finally:
        connection.close()

    task_report["vibe_task"] = str(task_id)
    task_report["write_mode"] = "apply"
    facts.update(
        {
            "selected.project_id": str(project_id),
            "selected.project_name": local_project_name,
            "selected.repo_id": str(repo_id),
            "selected.repo_path": repo_root,
            "selected.repo_name": repo_name,
            "selected.project_repo_id": str(link_id),
            "vibe_task": str(task_id),
        }
    )
    post_apply = collect_plancha_status(
        repo=repo,
        base=base,
        repo_slug=repo_slug,
        db_path=selected_db,
        repo_path=repo_root,
        project_name=local_project_name,
        service_url=service_url,
        probe_service=False,
    )
    for key, value in post_apply["facts"].items():
        if key.startswith(("count.", "tasks.status.", "selected.")):
            facts[f"post_apply.{key}"] = value
    changes.extend(
        [
            {"surface": "vibe.projects", "action": project_action, "id": str(project_id)},
            {"surface": "vibe.repos", "action": repo_action, "id": str(repo_id)},
            {"surface": "vibe.project_repos", "action": link_action, "id": str(link_id)},
            {"surface": "vibe.tasks", "action": task_action, "id": str(task_id)},
        ]
    )
    checks.append(_check("vibe_db_write", "passed", "local Vibe rows applied"))
    checks.append(
        _check(
            "post_apply_readback",
            "passed" if not post_apply["blockers"] else "warning",
            "local Vibe rows re-read after apply",
        )
    )
    checks.append(_check("apply_boundary", "passed", "local Vibe only; no GitHub or repo metadata writes"))
    warnings.append("record returned local Vibe ids only in private run evidence unless a task explicitly sanitizes them")

    return {
        "command": "plancha-apply",
        "repo": plan["repo"],
        "repo_slug": repo_slug,
        "task": plan["task"],
        "status": "ok",
        "facts": facts,
        "mapping": MAPPING,
        "plancha_task": task_report,
        "planned_actions": plan["planned_actions"],
        "applied": True,
        "changes": changes,
        "checks": checks,
        "warnings": warnings,
        "blockers": blockers,
    }


def plancha_status_command(args: Namespace) -> int:
    report = collect_plancha_status(
        repo=args.repo,
        base=args.base,
        repo_slug=args.repo_slug,
        db_path=args.db,
        repo_path=args.repo_path,
        project_name=args.project_name,
        service_url=args.service_url,
        probe_service=not args.no_service_probe,
    )
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        _emit_plancha_status_report(report, operator_only=args.operator_only)
    return 1 if report["blockers"] else 0


def plancha_task_command(args: Namespace) -> int:
    report = collect_plancha_task_plan(
        repo=args.repo,
        base=args.base,
        repo_slug=args.repo_slug,
        db_path=args.db,
        repo_path=args.repo_path,
        project_name=args.project_name,
        service_url=args.service_url,
        probe_service=not args.no_service_probe,
        task=args.task,
        title=args.title,
        summary=args.summary,
        branch=args.branch,
        status=args.status,
        issue=args.issue,
        pr=args.pr,
        project_item=args.project_item,
        vibe_task=args.vibe_task,
    )
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        emit_report(report, json_output=False)
    return 1 if report["blockers"] else 0


def plancha_apply_command(args: Namespace) -> int:
    report = collect_plancha_apply(
        repo=args.repo,
        base=args.base,
        repo_slug=args.repo_slug,
        db_path=args.db,
        repo_path=args.repo_path,
        project_name=args.project_name,
        service_url=args.service_url,
        probe_service=not args.no_service_probe,
        task=args.task,
        title=args.title,
        summary=args.summary,
        branch=args.branch,
        status=args.status,
        issue=args.issue,
        pr=args.pr,
        project_item=args.project_item,
        vibe_task=args.vibe_task,
        apply=args.apply,
    )
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        emit_report(report, json_output=False)
    return 1 if report["blockers"] else 0
