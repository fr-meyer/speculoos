"""GitHub/Vibe surface metadata helpers."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

DEFAULT_OPENCLAW_BROKER = "/home/node/.openclaw/bin/mergeguez"


def default_broker_command() -> str:
    """Prefer the OpenClaw host-side broker wrapper when it exists."""

    if Path(DEFAULT_OPENCLAW_BROKER).exists():
        return DEFAULT_OPENCLAW_BROKER
    return "mergeguez"


def broker_available(command: str | None = None) -> bool:
    broker = command or default_broker_command()
    if "/" in broker:
        return Path(broker).exists()
    return shutil.which(broker) is not None


def _block(text: str, key: str) -> str:
    match = re.search(rf"(?ms)^{re.escape(key)}:\n(?P<body>(?:  .*\n?)*)", text)
    return match.group("body") if match else ""


def _field(block: str, key: str) -> str | None:
    match = re.search(rf"(?m)^  {re.escape(key)}:\s*(.*?)\s*$", block)
    if not match:
        return None
    value = match.group(1).strip().strip("'").strip('"')
    if not value or value == "null":
        return None
    return value


def _positive_int(value: str | None) -> str | None:
    if value and value.isdigit() and int(value) > 0:
        return value
    return None


def load_github_surface(repo: Path) -> dict[str, Any]:
    path = repo / ".speculoos" / "surfaces" / "github.yaml"
    if not path.exists():
        return {"path": str(path), "exists": False, "metadata": {}}
    text = path.read_text(encoding="utf-8")
    project = _block(text, "project_v2") or _block(text, "project")
    current = _block(text, "current_task")
    metadata = {
        "project_number": _positive_int(_field(project, "number")),
        "current_task_id": _field(current, "id"),
        "issue": _positive_int(_field(current, "issue")),
        "pull_request": _positive_int(_field(current, "pull_request")),
        "project_item": _field(current, "project_item"),
        "mentions_project_sync_pending": bool(re.search(r"ProjectV2 item sync.*pending", text, re.IGNORECASE)),
    }
    return {"path": str(path), "exists": True, "text": text, "metadata": metadata}


def needs_project_sync(metadata: dict[str, Any]) -> bool:
    has_content = bool(metadata.get("issue") or metadata.get("pull_request"))
    return has_content and not metadata.get("project_item")


def broker_repo_alias(repo: Path, repo_slug: str | None, explicit: str | None = None) -> str:
    if explicit:
        return explicit
    if repo_slug and "/" in repo_slug:
        return repo_slug.rsplit("/", 1)[1].lower()
    return repo.name.lower()


def add_project_content(
    *,
    broker_command: str,
    broker_repo: str,
    content_kind: str,
    project_number: str,
    content_number: str,
    status: str | None,
) -> tuple[dict[str, Any], str | None]:
    if content_kind not in {"issue", "pr"}:
        return {}, f"unsupported ProjectV2 content kind: {content_kind}"
    command = [
        broker_command,
        f"project-add-{content_kind}",
        broker_repo,
        project_number,
        content_number,
        "--with-project-token",
    ]
    if status:
        command.extend(["--status", status])
    command.append("--json")
    try:
        result = subprocess.run(command, check=False, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    except OSError as exc:
        return {}, f"broker ProjectV2 sync failed to start: {exc}"
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        return {}, f"broker ProjectV2 sync failed: {detail[:500]}"
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        return {}, f"broker ProjectV2 sync returned invalid JSON: {exc}"
    if not isinstance(payload, dict):
        return {}, "broker ProjectV2 sync JSON must be an object"

    allowed = {"project_number", "project_title", "item_id", "content_url", "content_title", "status", "already_present"}
    return {key: payload.get(key) for key in allowed if key in payload}, None


def update_issue(
    *,
    broker_command: str,
    broker_repo: str,
    issue_number: str,
    state: str,
    state_reason: str | None,
) -> tuple[dict[str, Any], str | None]:
    command = [
        broker_command,
        "issue-update",
        broker_repo,
        issue_number,
        "--state",
        state,
    ]
    if state_reason:
        command.extend(["--state-reason", state_reason])
    command.append("--json")
    try:
        result = subprocess.run(command, check=False, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    except OSError as exc:
        return {}, f"broker issue update failed to start: {exc}"
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        return {}, f"broker issue update failed: {detail[:500]}"
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        return {}, f"broker issue update returned invalid JSON: {exc}"
    if not isinstance(payload, dict):
        return {}, "broker issue update JSON must be an object"

    allowed = {"number", "title", "state", "html_url", "updated_at"}
    return {key: payload.get(key) for key in allowed if key in payload}, None
