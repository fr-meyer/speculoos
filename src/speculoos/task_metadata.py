"""Task metadata loading and command-input hydration helpers."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

import yaml

TASK_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\Z")
SAFE_BRANCH_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/+-]*\Z")
HEX_SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")
GIT_OID_RE = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
RITOURNELLE_TASK_KIND = "ritournelle_task"
RITOURNELLE_TASK_SCHEMA_VERSION = "0.1"
RITOURNELLE_TASK_SCHEMA_VERSIONS = {"0.1", "0.2"}
RITOURNELLE_TASK_STATUSES = {"planned", "in_progress", "blocked", "completed", "skipped"}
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


def canonical_payload_sha256(value: object) -> str:
    """Hash one JSON-compatible value with a stable, whitespace-free encoding."""

    encoded = json.dumps(
        value,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def task_contract_bytes(payload: dict[str, Any]) -> bytes:
    """Serialize one task contract to deterministic UTF-8 YAML bytes."""

    text = yaml.safe_dump(
        payload,
        allow_unicode=True,
        default_flow_style=False,
        sort_keys=False,
        width=1000,
    )
    return text.encode("utf-8")


def task_contract_sha256(payload: dict[str, Any]) -> str:
    """Return the digest of the exact serialized task-contract bytes."""

    return hashlib.sha256(task_contract_bytes(payload)).hexdigest()


def task_contract_payload_sha256(payload: dict[str, Any]) -> str:
    """Bind every top-level contract field except the self-describing identity."""

    return canonical_payload_sha256(
        {key: value for key, value in payload.items() if key != "identity"}
    )


def _safe_contract_path(value: object) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    text = value.strip()
    components = text.split("/")
    path = PurePosixPath(text)
    return not (
        text != value
        or path.is_absolute()
        or any(part in {"", ".", ".."} for part in components)
        or "\\" in text
    )


def _safe_branch_alias(value: object) -> bool:
    if not isinstance(value, str):
        return False
    text = value.strip()
    components = text.split("/") if text else []
    return bool(
        text
        and SAFE_BRANCH_RE.fullmatch(text)
        and text != "@"
        and not text.startswith(("-", ".", "/"))
        and not text.endswith((".", "/"))
        and not any(token in text for token in ("..", "@{", "//", ":"))
        and all(
            component
            and not component.startswith(".")
            and not component.endswith(".lock")
            for component in components
        )
    )


def validate_task_contract(payload: dict[str, Any]) -> tuple[str, ...]:
    """Validate the immutable identity carried by a Ritournelle task contract."""

    errors: list[str] = []
    required = (
        "schema_version",
        "kind",
        "id",
        "project_id",
        "episode_id",
        "status",
        "objective",
        "run_location",
        "base_branch",
        "branch",
        "acceptance_criteria",
        "dependencies",
        "scope",
        "validation",
        "delivery_policy",
        "source",
        "identity",
    )
    for field in required:
        if field not in payload:
            errors.append(f"task contract is missing required field {field}")
    if errors:
        return tuple(errors)

    schema_version = str(payload.get("schema_version"))
    if schema_version not in RITOURNELLE_TASK_SCHEMA_VERSIONS:
        errors.append("task contract schema_version must be 0.1 or 0.2")
    else:
        # Imported locally because task_contracts uses this module's digest helpers.
        from .task_contracts import validate_task_contract_claims

        errors.extend(validate_task_contract_claims(payload))
    if payload.get("kind") != RITOURNELLE_TASK_KIND:
        errors.append(f"task contract kind must be {RITOURNELLE_TASK_KIND}")
    for field in ("id", "project_id", "episode_id"):
        value = payload.get(field)
        if not isinstance(value, str) or not TASK_ID_RE.fullmatch(value):
            errors.append(f"task contract {field} must be a path-safe id")

    task_id = payload.get("id")
    base_branch = payload.get("base_branch")
    head_branch = payload.get("branch")
    if payload.get("status") not in RITOURNELLE_TASK_STATUSES:
        errors.append("task contract status must use the Feuilleton lifecycle vocabulary")
    if not isinstance(payload.get("objective"), str) or not payload["objective"].strip():
        errors.append("task contract objective must be a non-empty string")
    run_location = payload.get("run_location")
    if not isinstance(run_location, dict):
        errors.append("task contract run_location must be an object")
    else:
        if run_location.get("strategy") not in {"feature_branch", "new-worktree"}:
            errors.append(
                "task contract run_location.strategy must be feature_branch or new-worktree"
            )
        if run_location.get("branch") != head_branch:
            errors.append("task contract run_location.branch must match branch")
    if base_branch != "dev":
        errors.append("task contract base_branch must be dev")
    if not _safe_branch_alias(head_branch) or head_branch == base_branch:
        errors.append("task contract branch must be an explicit safe isolated head branch")

    acceptance = payload.get("acceptance_criteria")
    if not isinstance(acceptance, list) or not acceptance or not all(isinstance(item, str) and item for item in acceptance):
        errors.append("task contract acceptance_criteria must be a non-empty string list")

    dependencies = payload.get("dependencies")
    dependency_pairs: list[tuple[str, str]] = []
    if not isinstance(dependencies, list):
        errors.append("task contract dependencies must be a list")
    else:
        for index, dependency in enumerate(dependencies):
            if not isinstance(dependency, dict):
                errors.append(f"task contract dependencies[{index}] must be an object")
                continue
            episode_id = dependency.get("episode_id")
            dependency_task_id = dependency.get("task_id")
            if not isinstance(episode_id, str) or not TASK_ID_RE.fullmatch(episode_id):
                errors.append(
                    f"task contract dependencies[{index}].episode_id must be a path-safe id"
                )
            if not isinstance(dependency_task_id, str) or not TASK_ID_RE.fullmatch(
                dependency_task_id
            ):
                errors.append(
                    f"task contract dependencies[{index}].task_id must be a path-safe id"
                )
            if isinstance(episode_id, str) and isinstance(dependency_task_id, str):
                dependency_pairs.append((episode_id, dependency_task_id))
        if len(dependency_pairs) != len(set(dependency_pairs)):
            errors.append("task contract dependencies must not contain duplicate bindings")
        if any(dependency_task_id == task_id for _, dependency_task_id in dependency_pairs):
            errors.append("task contract dependencies must not reference the task itself")

    scope = payload.get("scope")
    allowed_paths = scope.get("allowed_paths") if isinstance(scope, dict) else None
    if not isinstance(allowed_paths, list) or not allowed_paths:
        errors.append("task contract scope.allowed_paths must be a non-empty list")
    elif not all(_safe_contract_path(path) for path in allowed_paths):
        errors.append("task contract scope.allowed_paths must contain only repo-relative paths")
    validation = payload.get("validation")
    if not isinstance(validation, list) or not validation or not all(
        isinstance(command, str) and command for command in validation
    ):
        errors.append("task contract validation must be a non-empty string list")

    delivery_policy = payload.get("delivery_policy")
    expected_delivery = {
        "mode": "inherit_branch_policy",
        "policy": "feature_to_dev",
        "target_branch": "dev",
    }
    if delivery_policy != expected_delivery:
        errors.append("task contract delivery_policy must bind feature_to_dev through inherit_branch_policy")

    source = payload.get("source")
    if not isinstance(source, dict):
        errors.append("task contract source must be an object")
    else:
        if not GIT_OID_RE.fullmatch(str(source.get("head_sha", ""))):
            errors.append("task contract source.head_sha must be a full Git object id")
        for kind in ("fresque", "feuilleton"):
            binding = source.get(kind)
            if not isinstance(binding, dict):
                errors.append(f"task contract source.{kind} must be an object")
                continue
            if not _safe_contract_path(binding.get("path")):
                errors.append(f"task contract source.{kind}.path must be repo-relative")
            if not GIT_OID_RE.fullmatch(str(binding.get("blob_sha", ""))):
                errors.append(f"task contract source.{kind}.blob_sha must be a full Git object id")
            if not HEX_SHA256_RE.fullmatch(str(binding.get("sha256", ""))):
                errors.append(f"task contract source.{kind}.sha256 must be a lowercase SHA-256 digest")
        if source.get("fresque_task_id") != task_id:
            errors.append("task contract source.fresque_task_id must match the task id")
        if source.get("feuilleton_episode_id") != payload.get("episode_id"):
            errors.append(
                "task contract source.feuilleton_episode_id must match the episode id"
            )

    identity = payload.get("identity")
    if not isinstance(identity, dict):
        errors.append("task contract identity must be an object")
    else:
        expected_direct = {
            "task_id": task_id,
            "base_branch": base_branch,
            "head_branch": head_branch,
            "source_head_sha": source.get("head_sha") if isinstance(source, dict) else None,
        }
        for field, expected in expected_direct.items():
            if identity.get(field) != expected:
                errors.append(f"task contract identity.{field} does not match its bound value")
        digests = {
            "contract_payload_sha256": task_contract_payload_sha256(payload),
            "dependencies_sha256": canonical_payload_sha256(dependencies),
            "scope_sha256": canonical_payload_sha256(scope),
            "validation_sha256": canonical_payload_sha256(validation),
            "delivery_policy_sha256": canonical_payload_sha256(delivery_policy),
        }
        for field, expected in digests.items():
            if identity.get(field) != expected:
                errors.append(f"task contract identity.{field} does not match the contract payload")
    return tuple(errors)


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
    if payload.get("kind") == RITOURNELLE_TASK_KIND:
        errors.extend(validate_task_contract(payload))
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
