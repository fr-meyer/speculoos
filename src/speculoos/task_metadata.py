"""Task metadata loading and command-input hydration helpers."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

import yaml

TASK_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\Z")
_ACTIVE_EXECUTOR_STATUSES = {"active", "enabled", "primary", "required", "selected"}
_EXECUTOR_ALIASES = {
    "codex": "codex-only",
    "codex_review": "codex-only",
    "codex-review": "codex-only",
    "cursor": "cursor-worker-first",
    "cursor_worker": "cursor-worker-first",
    "cursor-worker": "cursor-worker-first",
    "opencode": "opencode",
}


@dataclass(frozen=True)
class TaskMetadata:
    """One safely resolved task metadata file."""

    task: str | None
    path: Path | None
    payload: dict[str, Any]
    exists: bool
    errors: tuple[str, ...] = ()

    @property
    def relative_path(self) -> str | None:
        if self.path is None:
            return None
        return f".speculoos/tasks/{self.path.name}"


def load_task_metadata(repo: Path, task: str | None) -> TaskMetadata:
    """Load one task mapping without allowing task ids to escape the task directory."""

    if not task:
        return TaskMetadata(task=None, path=None, payload={}, exists=False)
    if not TASK_ID_RE.fullmatch(task):
        return TaskMetadata(
            task=task,
            path=None,
            payload={},
            exists=False,
            errors=("task id must be path-safe: use letters, numbers, dot, underscore, or hyphen",),
        )

    path = repo / ".speculoos" / "tasks" / f"{task}.yaml"
    if path.is_symlink():
        return TaskMetadata(
            task=task,
            path=path,
            payload={},
            exists=True,
            errors=(f"task metadata file must not be a symlink: {path.name}",),
        )
    if not path.exists():
        return TaskMetadata(task=task, path=path, payload={}, exists=False)

    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return TaskMetadata(
            task=task,
            path=path,
            payload={},
            exists=True,
            errors=(f"task metadata could not be read as UTF-8: {path.name}",),
        )
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        location = f" at line {mark.line + 1}, column {mark.column + 1}" if mark is not None else ""
        return TaskMetadata(
            task=task,
            path=path,
            payload={},
            exists=True,
            errors=(f"task metadata is not valid YAML: {path.name}{location}",),
        )
    if not isinstance(raw, dict):
        return TaskMetadata(
            task=task,
            path=path,
            payload={},
            exists=True,
            errors=(f"task metadata must contain a YAML mapping: {path.name}",),
        )

    payload = dict(raw)
    recorded_id = _clean_text(payload.get("id"))
    errors: list[str] = []
    if not recorded_id:
        errors.append(f"task metadata id is missing: {path.name}")
    elif recorded_id != task:
        errors.append(f"task metadata id mismatch: requested {task}, found {recorded_id}")
    return TaskMetadata(task=task, path=path, payload=payload, exists=True, errors=tuple(errors))


def _clean_text(value: object) -> str | None:
    if value is None or isinstance(value, (dict, list, tuple, set)):
        return None
    text = str(value).strip()
    return text or None


def _mapping_at(payload: dict[str, Any], path: tuple[str, ...]) -> dict[str, Any] | None:
    value: Any = payload
    for key in path:
        if not isinstance(value, dict) or key not in value:
            return None
        value = value[key]
    return value if isinstance(value, dict) else None


def _value_at(payload: dict[str, Any], path: tuple[str, ...]) -> Any:
    value: Any = payload
    for key in path:
        if not isinstance(value, dict) or key not in value:
            return None
        value = value[key]
    return value


def _first_text(payload: dict[str, Any], paths: Iterable[tuple[str, ...]]) -> str | None:
    for path in paths:
        value = _value_at(payload, path)
        text = _clean_text(value)
        if text:
            return text
    return None


def _text_list(value: object) -> list[str]:
    if isinstance(value, str):
        text = value.strip()
        return [text] if text else []
    if not isinstance(value, (list, tuple)):
        return []
    values: list[str] = []
    for item in value:
        text = _clean_text(item)
        if text:
            values.append(text)
    return values


def _first_list(payload: dict[str, Any], paths: Iterable[tuple[str, ...]]) -> list[str]:
    for path in paths:
        values = _text_list(_value_at(payload, path))
        if values:
            return values
    return []


def _metadata_summary(payload: dict[str, Any]) -> str | None:
    direct = _first_text(payload, (("summary",), ("objective",)))
    if direct:
        return direct
    for key in ("summary", "scope"):
        values = _text_list(payload.get(key))
        if values:
            return "; ".join(values)
    return None


def _metadata_executor(payload: dict[str, Any]) -> str | None:
    direct = _first_text(
        payload,
        (("executor",), ("executor_lane",), ("workflow", "executor"), ("planning", "executor")),
    )
    if direct:
        return _EXECUTOR_ALIASES.get(direct.lower(), direct)

    lanes = _mapping_at(payload, ("executor_lanes",))
    if not lanes:
        return None
    selected: list[str] = []
    for lane, configuration in lanes.items():
        if isinstance(configuration, dict):
            status = _clean_text(configuration.get("status"))
        else:
            status = _clean_text(configuration)
        if status and status.lower() in _ACTIVE_EXECUTOR_STATUSES:
            selected.append(_EXECUTOR_ALIASES.get(str(lane).lower(), str(lane)))
    return selected[0] if len(set(selected)) == 1 else None


def task_validation_commands(payload: dict[str, Any]) -> list[str]:
    """Return validation commands from current and legacy task field shapes."""

    return _first_list(
        payload,
        (
            ("validation",),
            ("validations",),
            ("validation_commands",),
            ("validation", "commands"),
            ("workflow", "validation"),
        ),
    )


def hydrate_preflight_inputs(
    payload: dict[str, Any],
    *,
    branch: str | None,
    title: str | None,
    summary: str | None,
    acceptance: list[str],
    write_paths: list[str],
    validations: list[str],
    executor: str | None,
    branch_plan: str | None,
    private_data_scan: str | None,
    publish_authority: str | None,
) -> tuple[dict[str, Any], dict[str, str]]:
    """Fill missing preflight inputs from task metadata; explicit CLI values win."""

    metadata_branch = _first_text(payload, (("branch",), ("working_branch",)))
    metadata_base = _first_text(payload, (("base_branch",), ("base",))) or "dev"
    metadata_branch_plan = _first_text(payload, (("branch_plan",), ("planning", "branch_plan")))
    if not metadata_branch_plan and metadata_branch:
        metadata_branch_plan = f"use task branch {metadata_branch} from {metadata_base}"

    review_private_data = _first_text(payload, (("review", "private_data_check"),))
    metadata_private_data = _first_text(
        payload,
        (
            ("private_data_scan",),
            ("private_data", "scan_expectation"),
            ("safety", "private_data_scan"),
        ),
    )
    if not metadata_private_data and review_private_data:
        metadata_private_data = f"task review private-data check: {review_private_data}"

    metadata_values: dict[str, Any] = {
        "branch": metadata_branch,
        "title": _first_text(payload, (("title",),)),
        "summary": _metadata_summary(payload),
        "acceptance": _first_list(payload, (("acceptance",), ("acceptance_criteria",))),
        "write_paths": _first_list(
            payload,
            (
                ("write_paths",),
                ("allowed_paths",),
                ("write_scope", "allowed"),
                ("scope", "allowed_paths"),
            ),
        ),
        "validations": task_validation_commands(payload),
        "executor": _metadata_executor(payload),
        "branch_plan": metadata_branch_plan,
        "private_data_scan": metadata_private_data,
        "publish_authority": _first_text(
            payload,
            (("publish_authority",), ("authority", "publish"), ("publication", "authority")),
        ),
    }
    explicit_values: dict[str, Any] = {
        "branch": branch,
        "title": title,
        "summary": summary,
        "acceptance": list(acceptance),
        "write_paths": list(write_paths),
        "validations": list(validations),
        "executor": executor,
        "branch_plan": branch_plan,
        "private_data_scan": private_data_scan,
        "publish_authority": publish_authority,
    }

    values: dict[str, Any] = {}
    sources: dict[str, str] = {}
    for name, explicit in explicit_values.items():
        missing = explicit is None or (isinstance(explicit, str) and not explicit.strip()) or explicit == []
        metadata_value = metadata_values[name]
        if not missing:
            values[name] = explicit
            sources[name] = "cli"
        elif metadata_value is not None and metadata_value != []:
            values[name] = metadata_value
            sources[name] = "task_metadata"
        else:
            values[name] = explicit
            sources[name] = "missing"
    return values, sources
