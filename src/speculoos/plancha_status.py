"""Read-only local Vibe/Plancha surface status and task mapping."""

from __future__ import annotations

import json
import sqlite3
import subprocess
from argparse import Namespace
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urljoin
from urllib.request import Request, urlopen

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

PLANCHA_TASK_STATUSES = ("todo", "inprogress", "inreview", "done")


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


def _sqlite_readonly_uri(db_path: Path) -> str:
    return f"file:{quote(str(db_path.resolve()), safe='/:')}?mode=ro"


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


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


def _first_project_name_match(connection: sqlite3.Connection, project_name: str) -> dict[str, Any] | None:
    row = connection.execute(
        """
        SELECT id, name
        FROM projects
        WHERE name = ?
        ORDER BY updated_at DESC
        LIMIT 1
        """,
        (project_name,),
    ).fetchone()
    if row is None:
        return None
    project_id, name = row
    return {
        "project_id": project_id,
        "project_name": name,
        "repo_id": None,
        "repo_path": None,
        "repo_name": None,
        "default_target_branch": None,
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

    warnings: list[str] = []
    blockers: list[str] = []
    checks: list[dict[str, str]] = []

    if repo_error:
        blockers.append(repo_error)
        checks.append(_check("repo_root", "blocked", repo_error))
    else:
        checks.append(_check("repo_root", "passed", str(root)))

    if probe_service:
        service_facts, service_warnings, service_probe = _probe_service(service_url)
        facts.update(service_facts)
        warnings.extend(service_warnings)
        service_status = "passed" if service_probe["root"] == "200" else "warning"
        checks.append(_check("service_probe", service_status, f"/api={service_probe['api_kind']}"))
    else:
        checks.append(_check("service_probe", "skipped", "disabled by --no-service-probe"))

    if not selected_db.exists():
        blockers.append(f"Vibe SQLite database not found: {selected_db}")
        checks.append(_check("vibe_db_read_only", "blocked", "database missing"))
        return {
            "command": "plancha-status",
            "repo": str(root),
            "repo_slug": repo_slug,
            "status": "blocked",
            "facts": facts,
            "mapping": MAPPING,
            "checks": checks,
            "warnings": warnings,
            "blockers": blockers,
        }

    try:
        connection = sqlite3.connect(_sqlite_readonly_uri(selected_db), uri=True)
    except sqlite3.Error as error:
        blockers.append(f"failed to open Vibe SQLite database read-only: {error}")
        checks.append(_check("vibe_db_read_only", "blocked", str(error)))
        return {
            "command": "plancha-status",
            "repo": str(root),
            "repo_slug": repo_slug,
            "status": "blocked",
            "facts": facts,
            "mapping": MAPPING,
            "checks": checks,
            "warnings": warnings,
            "blockers": blockers,
        }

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
            selected = _first_project_name_match(connection, project_name) if project_name else None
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
            checks.append(_check("repo_mapping", "passed", f"matched by {selected['source']}"))

    checks.append(_check("write_boundary", "passed", "no Vibe/GitHub/repo writes performed"))
    return {
        "command": "plancha-status",
        "repo": str(root),
        "repo_slug": repo_slug,
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "mapping": MAPPING,
        "checks": checks,
        "warnings": warnings,
        "blockers": blockers,
    }


def _clean_optional(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = str(value).strip()
    return cleaned or None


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

    task_action = "update" if vibe_task else "create"
    actions.append(
        {
            "surface": "vibe.tasks",
            "action": task_action,
            "detail": f"{task_action} local task '{title}' with status {status}",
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
        emit_report(report, json_output=False)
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
