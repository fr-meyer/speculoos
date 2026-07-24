"""Deterministic, repo-local Ritournelle project initialization and reduction."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import stat
import subprocess
import time
from argparse import Namespace
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Callable

import yaml

try:
    import fcntl
except ImportError:  # pragma: no cover - unavailable on non-POSIX platforms
    fcntl = None  # type: ignore[assignment]

from .artifacts import ID_RE, is_safe_branch_alias, validate_artifact
from .reporting import emit_report
from .status import collect_status
from .task_metadata import (
    RITOURNELLE_TASK_KIND,
    RITOURNELLE_TASK_SCHEMA_VERSION,
    canonical_payload_sha256,
    task_contract_bytes,
    task_contract_payload_sha256,
    validate_task_contract,
)

PROJECT_SCHEMA_VERSION = "0.1"
PROJECT_KIND = "ritournelle"
JOURNAL_KIND = "ritournelle_private_journal"
JOURNAL_LOGICAL_ROOT = PurePosixPath("git-private:speculoos/ritournelle")
JOURNAL_PRIVATE_ROOT = PurePosixPath("speculoos/ritournelle")
TASK_CONTRACT_ROOT = PurePosixPath(".speculoos/task-contracts")
DELIVERY_POLICY = {
    "mode": "inherit_branch_policy",
    "policy": "feature_to_dev",
    "target_branch": "dev",
}
GIT_OBJECT_ID_LENGTHS = {40, 64}
REDUCER_EVENT_TYPES = {
    "project_initialized",
    "task_selected",
    "task_completed",
    "lease_acquired",
    "lease_released",
    "pause_set",
    "pause_cleared",
    "cancel_set",
    "manual_gate_set",
    "manual_gate_cleared",
}
DEFAULT_LEASE_OWNER = "ritournelle"
DEFAULT_LEASE_TTL_SECONDS = 300
DEFAULT_MAX_TRANSITIONS = 10_000


@dataclass(frozen=True)
class SourceBinding:
    """One source artifact proven byte-identical to its blob at HEAD."""

    kind: str
    path: str
    blob_sha: str
    sha256: str
    payload: dict[str, Any]

    def public(self) -> dict[str, str]:
        return {
            "path": self.path,
            "blob_sha": self.blob_sha,
            "sha256": self.sha256,
        }


@dataclass(frozen=True)
class MaterializedContract:
    """One deterministic episode task contract and its exact bytes."""

    task_id: str
    episode_id: str
    path: str
    payload: dict[str, Any]
    content: bytes
    sha256: str

    def summary(self, *, include_content: bool = False) -> dict[str, Any]:
        result: dict[str, Any] = {
            "task_id": self.task_id,
            "episode_id": self.episode_id,
            "path": self.path,
            "sha256": self.sha256,
        }
        if include_content:
            result["payload"] = self.payload
            result["yaml"] = self.content.decode("utf-8")
        return result


@dataclass(frozen=True)
class TransactionOutput:
    """One file to create as part of the all-or-nothing apply transaction."""

    path: str
    content: bytes
    mode: int
    required_existing_mode: int | None = None
    root: Path | None = None


@dataclass
class StagedOutput:
    """One same-directory temporary file retained until commit or rollback."""

    output: TransactionOutput
    parent: int
    parent_path: Path
    temporary_name: str
    temporary_stat: os.stat_result
    created: bool = False
    created_stat: os.stat_result | None = None


@dataclass(frozen=True)
class CreatedDirectory:
    """One directory created through a verified parent descriptor."""

    path: Path
    metadata: os.stat_result
    root: Path | None = None


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _string_list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item.strip() for item in value if isinstance(item, str) and item.strip()]


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


def _git_text(repo: Path, *args: str) -> str | None:
    result = _git(repo, *args)
    if result.returncode != 0:
        return None
    try:
        return result.stdout.decode("ascii").strip()
    except UnicodeDecodeError:
        return None


def _is_full_git_object_id(value: str) -> bool:
    return len(value) in GIT_OBJECT_ID_LENGTHS and all(
        character in "0123456789abcdef" for character in value
    )


def _resolve_source_path(repo: Path, raw_path: object, kind: str, blockers: list[str]) -> tuple[Path, str] | None:
    text = _text(raw_path)
    if not text:
        blockers.append(f"ritournelle project-init needs --{kind}-file")
        return None
    if "\\" in text or any(part == ".." for part in PurePosixPath(text).parts):
        blockers.append(f"{kind} source must not contain parent path segments")
        return None
    supplied = Path(text)
    repo_root = Path(os.path.abspath(repo))
    candidate = supplied if supplied.is_absolute() else repo_root / supplied
    try:
        relative = Path(os.path.abspath(candidate)).relative_to(repo_root).as_posix()
    except ValueError:
        blockers.append(f"{kind} source must stay inside the repository")
        return None
    pure = PurePosixPath(relative)
    expected_parent = f".speculoos/{kind}s"
    if (
        pure.is_absolute()
        or any(part == ".." for part in pure.parts)
        or "\\" in relative
        or not relative.startswith(f"{expected_parent}/")
        or pure.suffix not in {".yaml", ".yml"}
    ):
        blockers.append(f"{kind} source must be a YAML artifact under {expected_parent}/")
        return None
    current = repo
    for part in pure.parts:
        current = current / part
        if current.is_symlink():
            blockers.append(f"{kind} source must not traverse a symlink: {relative}")
            return None
    return repo / relative, relative


def _git_index_entry(repo: Path, relative: str) -> tuple[str, str] | None:
    result = _git(repo, "ls-files", "--stage", "--", relative)
    try:
        lines = [line for line in result.stdout.decode("utf-8").splitlines() if line]
    except UnicodeDecodeError:
        return None
    if result.returncode != 0 or len(lines) != 1:
        return None
    fields = lines[0].split(maxsplit=3)
    if len(fields) != 4:
        return None
    mode, blob_sha, stage, indexed_path = fields
    if (
        mode not in {"100644", "100755"}
        or not _is_full_git_object_id(blob_sha)
        or stage != "0"
        or indexed_path != relative
    ):
        return None
    return mode, blob_sha


def _read_source_descriptor(
    repo: Path,
    relative: str,
    kind: str,
    blockers: list[str],
) -> bytes | None:
    if not _descriptor_transaction_supported():
        blockers.append(f"{kind} source requires no-follow directory descriptor support")
        return None

    path = repo / relative
    parent, status = _open_output_parent(repo, path, create=False)
    if parent is None or status != "ok":
        blockers.append(f"{kind} source parent is missing or unsafe")
        return None
    descriptor: int | None = None
    try:
        if not _output_parent_matches_path(repo, path, parent):
            blockers.append(f"{kind} source parent changed before descriptor read")
            return None
        before = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
        if not stat.S_ISREG(before.st_mode):
            blockers.append(f"{kind} source is not a stable regular indexed file")
            return None
        flags = (
            os.O_RDONLY
            | getattr(os, "O_NONBLOCK", 0)
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_CLOEXEC", 0)
        )
        descriptor = os.open(path.name, flags, dir_fd=parent)
        opened = os.fstat(descriptor)
        current = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
        if (
            not stat.S_ISREG(opened.st_mode)
            or not os.path.samestat(before, opened)
            or not os.path.samestat(opened, current)
        ):
            blockers.append(f"{kind} source is not a stable regular indexed file")
            return None
        chunks: list[bytes] = []
        while True:
            chunk = os.read(descriptor, 65_536)
            if not chunk:
                break
            chunks.append(chunk)
        final_opened = os.fstat(descriptor)
        final_current = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
        if (
            not os.path.samestat(opened, final_opened)
            or not os.path.samestat(final_opened, final_current)
            or not _output_parent_matches_path(repo, path, parent)
        ):
            blockers.append(f"{kind} source changed during descriptor read")
            return None
        return b"".join(chunks)
    except OSError:
        blockers.append(f"{kind} source is not a stable no-follow indexed file")
        return None
    finally:
        if descriptor is not None:
            os.close(descriptor)
        os.close(parent)


def _load_exact_head_source(
    repo: Path,
    kind: str,
    raw_path: object,
    head_sha: str,
    expected_blob: str | None,
    blockers: list[str],
    checks: list[dict[str, str]],
) -> SourceBinding | None:
    resolved = _resolve_source_path(repo, raw_path, kind, blockers)
    if resolved is None:
        checks.append(_check(f"ritournelle_{kind}_source", "blocked", "invalid path"))
        return None
    path, relative = resolved
    index_entry = _git_index_entry(repo, relative)
    if index_entry is None:
        blockers.append(f"{kind} source must be a regular stage-0 indexed file: {relative}")
        checks.append(_check(f"ritournelle_{kind}_source", "blocked", "unsafe index entry"))
        return None
    _, index_blob = index_entry
    blob_sha = _git_text(repo, "rev-parse", f"{head_sha}:{relative}")
    if blob_sha is None:
        blockers.append(f"{kind} source is not a committed blob at exact HEAD: {relative}")
        checks.append(_check(f"ritournelle_{kind}_source", "blocked", "not committed at HEAD"))
        return None
    if index_blob != blob_sha:
        blockers.append(f"{kind} source index entry differs from exact HEAD: {relative}")
        checks.append(_check(f"ritournelle_{kind}_source", "blocked", "index drift"))
        return None
    committed = _git(repo, "cat-file", "blob", blob_sha)
    if committed.returncode != 0:
        blockers.append(f"cannot read committed {kind} source blob at exact HEAD")
        checks.append(_check(f"ritournelle_{kind}_source", "blocked", "blob unavailable"))
        return None
    current = _read_source_descriptor(repo, relative, kind, blockers)
    if current is None:
        checks.append(_check(f"ritournelle_{kind}_source", "blocked", "unsafe descriptor read"))
        return None
    if _git_index_entry(repo, relative) != index_entry:
        blockers.append(f"{kind} source index entry changed during descriptor read: {relative}")
        checks.append(_check(f"ritournelle_{kind}_source", "blocked", "index changed"))
        return None
    if current != committed.stdout:
        blockers.append(f"{kind} source has stale or uncommitted bytes relative to exact HEAD: {relative}")
        checks.append(_check(f"ritournelle_{kind}_source", "blocked", "worktree differs from HEAD blob"))
        return None
    if expected_blob and expected_blob != blob_sha:
        blockers.append(
            f"stale {kind} source digest: expected {expected_blob}, exact HEAD contains {blob_sha}"
        )
        checks.append(_check(f"ritournelle_{kind}_digest", "blocked", blob_sha))
        return None
    try:
        raw = yaml.safe_load(current.decode("utf-8"))
    except (UnicodeError, yaml.YAMLError):
        blockers.append(f"{kind} source must be valid UTF-8 YAML")
        checks.append(_check(f"ritournelle_{kind}_source", "blocked", "invalid YAML"))
        return None
    if not isinstance(raw, dict):
        blockers.append(f"{kind} source must contain a YAML mapping")
        checks.append(_check(f"ritournelle_{kind}_source", "blocked", "not a mapping"))
        return None
    validation = validate_artifact(raw, kind)
    if validation["blockers"]:
        blockers.extend(f"{kind} source: {message}" for message in validation["blockers"])
        checks.append(_check(f"ritournelle_{kind}_artifact", "blocked", "schema validation failed"))
        return None
    ready_state = raw.get("ready_state")
    if raw.get("status") != "ready" or not isinstance(ready_state, dict) or ready_state.get("status") != "ready":
        blockers.append(f"{kind} source must be explicitly ready at both status and ready_state.status")
        checks.append(_check(f"ritournelle_{kind}_readiness", "blocked", "not explicitly ready"))
        return None
    sha256 = hashlib.sha256(current).hexdigest()
    checks.extend(
        [
            _check(f"ritournelle_{kind}_source", "passed", relative),
            _check(f"ritournelle_{kind}_digest", "passed", blob_sha),
            _check(f"ritournelle_{kind}_readiness", "passed", "ready"),
        ]
    )
    return SourceBinding(
        kind=kind,
        path=relative,
        blob_sha=blob_sha,
        sha256=sha256,
        payload=dict(raw),
    )


def _normalized_policy_path(value: object) -> str | None:
    if not isinstance(value, str) or not value or value != value.strip() or "\\" in value:
        return None
    components = value.split("/")
    path = PurePosixPath(value)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in components):
        return None
    return path.as_posix()


def _path_contains(parent: str, child: str) -> bool:
    normalized_parent = _normalized_policy_path(parent)
    normalized_child = _normalized_policy_path(child)
    if normalized_parent is None or normalized_child is None:
        return True
    return normalized_child == normalized_parent or normalized_child.startswith(
        f"{normalized_parent}/"
    )


def _paths_overlap(left: str, right: str) -> bool:
    return _path_contains(left, right) or _path_contains(right, left)


def _validate_dependency_graph(episodes: list[dict[str, Any]], blockers: list[str]) -> None:
    ids = {_text(episode.get("id")) for episode in episodes}
    graph: dict[str, list[str]] = {}
    for episode in episodes:
        episode_id = _text(episode.get("id"))
        dependencies = _string_list(episode.get("dependencies"))
        graph[episode_id] = dependencies
        unknown = [dependency for dependency in dependencies if dependency not in ids]
        if unknown:
            blockers.append(
                f"episode {episode_id} has unknown dependencies: {', '.join(unknown)}"
            )

    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(episode_id: str, trail: list[str]) -> None:
        if episode_id in visiting:
            start = trail.index(episode_id) if episode_id in trail else 0
            blockers.append("Feuilleton dependency cycle: " + " -> ".join(trail[start:] + [episode_id]))
            return
        if episode_id in visited:
            return
        visiting.add(episode_id)
        for dependency in graph.get(episode_id, []):
            if dependency in graph:
                visit(dependency, trail + [episode_id])
        visiting.remove(episode_id)
        visited.add(episode_id)

    for episode_id in graph:
        visit(episode_id, [])


def _validate_project_binding(
    fresque: SourceBinding,
    feuilleton: SourceBinding,
    blockers: list[str],
    checks: list[dict[str, str]],
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    starting_blockers = len(blockers)
    if fresque.payload.get("id") != feuilleton.payload.get("id"):
        blockers.append("Fresque and Feuilleton project ids do not match")
    if fresque.payload.get("task_id") != feuilleton.payload.get("task_id"):
        blockers.append("Fresque and Feuilleton task ids do not match")
    if fresque.payload.get("orchestration") != feuilleton.payload.get("orchestration"):
        blockers.append("Fresque and Feuilleton orchestration bindings do not match")

    raw_tasks = fresque.payload.get("tasks")
    raw_episodes = feuilleton.payload.get("episodes")
    if not isinstance(raw_tasks, list) or not all(isinstance(item, dict) for item in raw_tasks):
        blockers.append("Fresque tasks must be a list of objects")
        raw_tasks = []
    if not isinstance(raw_episodes, list) or not all(isinstance(item, dict) for item in raw_episodes):
        blockers.append("Feuilleton episodes must be a list of objects")
        raw_episodes = []
    tasks = [dict(item) for item in raw_tasks]
    episodes = [dict(item) for item in raw_episodes]
    _validate_dependency_graph(episodes, blockers)

    tasks_by_id: dict[str, list[dict[str, Any]]] = {}
    for task in tasks:
        tasks_by_id.setdefault(_text(task.get("id")), []).append(task)
    episodes_by_task: dict[str, list[dict[str, Any]]] = {}
    episodes_by_id: dict[str, dict[str, Any]] = {}
    for episode in episodes:
        episodes_by_task.setdefault(_text(episode.get("task_id")), []).append(episode)
        episodes_by_id[_text(episode.get("id"))] = episode

    duplicate_tasks = sorted(task_id for task_id, items in tasks_by_id.items() if not task_id or len(items) != 1)
    duplicate_episodes = sorted(
        task_id for task_id, items in episodes_by_task.items() if not task_id or len(items) != 1
    )
    if duplicate_tasks:
        blockers.append("ambiguous Fresque task bindings: " + ", ".join(duplicate_tasks))
    if duplicate_episodes:
        blockers.append("ambiguous Feuilleton task bindings: " + ", ".join(duplicate_episodes))

    fresque_ids = set(tasks_by_id)
    feuilleton_ids = set(episodes_by_task)
    missing_tasks = sorted(feuilleton_ids - fresque_ids)
    missing_episodes = sorted(fresque_ids - feuilleton_ids)
    if missing_tasks:
        blockers.append("Feuilleton episodes lack matching Fresque tasks: " + ", ".join(missing_tasks))
    if missing_episodes:
        blockers.append("Fresque tasks lack matching Feuilleton episodes: " + ", ".join(missing_episodes))

    raw_global_blocked = fresque.payload.get("blocked_paths")
    global_blocked = _string_list(raw_global_blocked)
    invalid_global_blocked = (
        [item for item in raw_global_blocked if _normalized_policy_path(item) is None]
        if isinstance(raw_global_blocked, list)
        else [raw_global_blocked]
    )
    if invalid_global_blocked:
        blockers.append("Fresque blocked_paths contains unsafe repo-relative paths")
    head_branches: dict[str, list[str]] = {}
    bindings: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for episode in episodes:
        task_id = _text(episode.get("task_id"))
        matches = tasks_by_id.get(task_id, [])
        if len(matches) != 1:
            continue
        task = matches[0]
        bindings.append((task, episode))
        episode_id = _text(episode.get("id"))
        raw_episode_paths = episode.get("allowed_paths")
        raw_task_paths = task.get("allowed_paths")
        episode_paths = _string_list(raw_episode_paths)
        task_paths = _string_list(raw_task_paths)
        if not isinstance(raw_episode_paths, list) or any(
            _normalized_policy_path(item) is None for item in raw_episode_paths
        ):
            blockers.append(f"episode {episode_id} has unsafe allowed paths")
        if not isinstance(raw_task_paths, list) or any(
            _normalized_policy_path(item) is None for item in raw_task_paths
        ):
            blockers.append(f"Fresque task {task_id} has unsafe allowed paths")
        if len(episode_paths) != len(set(episode_paths)):
            blockers.append(f"episode {episode_id} has duplicate allowed paths")
        if set(episode_paths) != set(task_paths):
            blockers.append(f"episode {episode_id} scope conflicts with its Fresque task")
        for path in episode_paths:
            for blocked_path in global_blocked:
                if _paths_overlap(path, blocked_path):
                    blockers.append(
                        f"episode {episode_id} path-policy conflict: {path} overlaps {blocked_path}"
                    )
        if episode.get("acceptance_criteria") != task.get("acceptance_criteria"):
            blockers.append(f"episode {episode_id} acceptance conflicts with its Fresque task")
        if episode.get("validation") != task.get("validation"):
            blockers.append(f"episode {episode_id} validation conflicts with its Fresque task")
        dependency_tasks = [
            _text(episodes_by_id.get(dependency, {}).get("task_id"))
            for dependency in _string_list(episode.get("dependencies"))
        ]
        if dependency_tasks != _string_list(task.get("depends_on")):
            blockers.append(f"episode {episode_id} dependency binding conflicts with its Fresque task")

        base_branch = _text(episode.get("base_branch"))
        run_location = episode.get("run_location")
        head_branch = _text(run_location.get("branch")) if isinstance(run_location, dict) else ""
        if base_branch != "dev":
            blockers.append(f"episode {episode_id} requests non-dev delivery")
        if not is_safe_branch_alias(head_branch) or head_branch == base_branch:
            blockers.append(f"episode {episode_id} needs a safe isolated head branch")
        elif head_branch:
            head_branches.setdefault(head_branch, []).append(episode_id)
        for candidate in (episode.get("delivery_policy"), task.get("delivery_policy")):
            if candidate is not None and candidate != DELIVERY_POLICY:
                blockers.append(f"episode {episode_id} requests a non-dev delivery policy")

    duplicate_head_branches = sorted(
        branch for branch, episode_ids in head_branches.items() if len(episode_ids) > 1
    )
    for branch in duplicate_head_branches:
        blockers.append(
            f"ambiguous isolated head branch {branch}: "
            + ", ".join(sorted(head_branches[branch]))
        )

    status = "passed" if len(blockers) == starting_blockers else "blocked"
    checks.append(_check("ritournelle_project_binding", status, str(len(bindings))))
    return bindings


def _build_task_contract(
    project_id: str,
    task: dict[str, Any],
    episode: dict[str, Any],
    episode_task_ids: dict[str, str],
    source_head: str,
    source: dict[str, Any],
) -> dict[str, Any]:
    scope = {"allowed_paths": list(episode["allowed_paths"])}
    validation = list(episode["validation"])
    dependencies = [
        {
            "episode_id": dependency,
            "task_id": episode_task_ids.get(dependency, ""),
        }
        for dependency in _string_list(episode.get("dependencies"))
    ]
    run_location = episode["run_location"]
    head_branch = run_location["branch"]
    payload: dict[str, Any] = {
        "schema_version": RITOURNELLE_TASK_SCHEMA_VERSION,
        "kind": RITOURNELLE_TASK_KIND,
        "id": episode["task_id"],
        "project_id": project_id,
        "episode_id": episode["id"],
        "status": episode["status"],
        "objective": episode["objective"],
        "run_location": dict(run_location),
        "base_branch": episode["base_branch"],
        "branch": head_branch,
        "acceptance_criteria": list(episode["acceptance_criteria"]),
        "dependencies": dependencies,
        "scope": scope,
        "validation": validation,
        "delivery_policy": dict(DELIVERY_POLICY),
        "source": {
            "head_sha": source_head,
            "fresque": dict(source["fresque"]),
            "feuilleton": dict(source["feuilleton"]),
            "fresque_task_id": task["id"],
            "feuilleton_episode_id": episode["id"],
        },
        "identity": {
            "task_id": episode["task_id"],
            "base_branch": episode["base_branch"],
            "head_branch": head_branch,
            "source_head_sha": source_head,
            "dependencies_sha256": canonical_payload_sha256(dependencies),
            "scope_sha256": canonical_payload_sha256(scope),
            "validation_sha256": canonical_payload_sha256(validation),
            "delivery_policy_sha256": canonical_payload_sha256(DELIVERY_POLICY),
        },
    }
    payload["identity"]["contract_payload_sha256"] = task_contract_payload_sha256(payload)
    return payload


def _serialize_json(payload: dict[str, Any]) -> bytes:
    return (json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _git_private_root(repo: Path) -> Path | None:
    # `--git-path .` follows linked-worktree gitfiles and resolves the actual
    # private directory, unlike assuming repo/.git is a directory.
    value = _git_text(repo, "rev-parse", "--path-format=absolute", "--git-path", ".")
    return Path(value).resolve() if value else None


def _git_private_path(repo: Path, relative: PurePosixPath) -> Path | None:
    """Resolve a private path through Git, including linked-worktree gitfiles."""
    value = _git_text(
        repo, "rev-parse", "--path-format=absolute", "--git-path", relative.as_posix()
    )
    return Path(value) if value else None


def _journal_logical_path(project_id: str) -> str:
    return (JOURNAL_LOGICAL_ROOT / project_id / "journal.json").as_posix()


def _descriptor_transaction_supported() -> bool:
    required_dir_fd = (os.open, os.mkdir, os.stat, os.link, os.unlink, os.rmdir)
    return (
        hasattr(os, "O_DIRECTORY")
        and hasattr(os, "O_NOFOLLOW")
        and all(function in os.supports_dir_fd for function in required_dir_fd)
        and os.stat in os.supports_follow_symlinks
        and os.link in os.supports_follow_symlinks
    )


def _directory_flags() -> int:
    return (
        os.O_RDONLY
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )


def _open_output_parent(
    repo: Path,
    path: Path,
    *,
    create: bool,
    created_dirs: list[CreatedDirectory] | None = None,
) -> tuple[int | None, str]:
    """Traverse an output parent through held no-follow directory descriptors."""

    repo_root = Path(os.path.abspath(repo))
    try:
        relative = path.relative_to(repo_root)
    except ValueError:
        return None, "unsafe"
    if not relative.parts or any(part in {"", ".", ".."} for part in relative.parts):
        return None, "unsafe"

    flags = _directory_flags()
    try:
        current = os.open(repo_root, flags)
    except OSError:
        return None, "unsafe"
    prefix = repo_root
    try:
        for part in relative.parts[:-1]:
            child_created = False
            try:
                child = os.open(part, flags, dir_fd=current)
            except FileNotFoundError:
                if not create:
                    os.close(current)
                    return None, "missing"
                try:
                    os.mkdir(part, 0o755, dir_fd=current)
                    child_created = True
                    os.fsync(current)
                except FileExistsError:
                    pass
                child = os.open(part, flags, dir_fd=current)
            prefix /= part
            if child_created and created_dirs is not None:
                created_dirs.append(
                    CreatedDirectory(path=prefix, metadata=os.fstat(child), root=repo_root)
                )
            os.close(current)
            current = child
    except OSError:
        os.close(current)
        return None, "unsafe"
    return current, "ok"


def _output_parent_matches_path(repo: Path, path: Path, parent: int) -> bool:
    current, status = _open_output_parent(repo, path, create=False)
    if current is None or status != "ok":
        return False
    try:
        return os.path.samestat(os.fstat(parent), os.fstat(current))
    except OSError:
        return False
    finally:
        os.close(current)


def _entry_stat(parent: int, name: str) -> os.stat_result | None:
    try:
        return os.stat(name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return None


def _same_inode(left: os.stat_result, right: os.stat_result) -> bool:
    return (left.st_dev, left.st_ino) == (right.st_dev, right.st_ino)


def _entry_state(
    parent: int,
    name: str,
    expected: bytes,
    *,
    required_mode: int | None = None,
) -> str:
    descriptor: int | None = None
    try:
        flags = (
            os.O_RDONLY
            | getattr(os, "O_NONBLOCK", 0)
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_CLOEXEC", 0)
        )
        try:
            descriptor = os.open(name, flags, dir_fd=parent)
        except FileNotFoundError:
            return "missing"
        opened = os.fstat(descriptor)
        current = os.stat(name, dir_fd=parent, follow_symlinks=False)
        if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(opened, current):
            return "unsafe"
        if required_mode is not None and stat.S_IMODE(opened.st_mode) != required_mode:
            return "wrong-mode"
        if opened.st_size != len(expected):
            return "different"
        chunks: list[bytes] = []
        remaining = len(expected) + 1
        while remaining > 0:
            chunk = os.read(descriptor, min(65_536, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        final_opened = os.fstat(descriptor)
        final_current = os.stat(name, dir_fd=parent, follow_symlinks=False)
        if (
            not stat.S_ISREG(final_opened.st_mode)
            or not os.path.samestat(opened, final_opened)
            or not os.path.samestat(final_opened, final_current)
        ):
            return "unsafe"
        if required_mode is not None and (
            stat.S_IMODE(final_opened.st_mode) != required_mode
            or stat.S_IMODE(final_current.st_mode) != required_mode
        ):
            return "wrong-mode"
        if final_opened.st_size != len(expected) or final_current.st_size != len(expected):
            return "different"
        return "identical" if b"".join(chunks) == expected else "different"
    except OSError:
        return "unsafe"
    finally:
        if descriptor is not None:
            os.close(descriptor)


def _destination_error(path: str, state: str) -> OSError:
    if state == "different":
        return OSError(f"unsafe overwrite refused for existing task or journal: {path}")
    if state == "wrong-mode":
        return OSError(f"unsafe permissions refused for private journal: {path} must be mode 0600")
    return OSError(f"unsafe overwrite refused for unsafe destination: {path}")


def _preflight_destination(
    repo: Path,
    relative: str,
    expected: bytes,
    blockers: list[str],
    *,
    required_mode: int | None = None,
) -> None:
    """Inspect one destination without following a raced parent, symlink, or FIFO."""

    support_error = "Ritournelle output preflight requires no-follow directory descriptor support"
    if not _descriptor_transaction_supported():
        if support_error not in blockers:
            blockers.append(support_error)
        return

    repo = Path(os.path.abspath(repo))
    path = repo / relative
    parent, status = _open_output_parent(repo, path, create=False)
    if parent is None:
        if status != "missing":
            blockers.append(f"destination parent is unsafe: {relative}")
        return
    try:
        if not _output_parent_matches_path(repo, path, parent):
            blockers.append(f"destination parent changed before preflight: {relative}")
            return
        state = _entry_state(
            parent,
            path.name,
            expected,
            required_mode=required_mode,
        )
    finally:
        os.close(parent)
    if state not in {"missing", "identical"}:
        blockers.append(str(_destination_error(relative, state)))


def _stage_output(
    repo: Path,
    output: TransactionOutput,
    parents: dict[str, int],
    created_dirs: list[CreatedDirectory],
) -> StagedOutput:
    root = output.root or repo
    path = root / output.path
    parent_key = path.parent.as_posix()
    parent = parents.get(parent_key)
    if parent is None:
        parent, status = _open_output_parent(
            root,
            path,
            create=True,
            created_dirs=created_dirs,
        )
        if parent is None or status != "ok":
            raise OSError(f"destination parent is unsafe: {output.path}")
        parents[parent_key] = parent
    if not _output_parent_matches_path(root, path, parent):
        raise OSError(f"destination parent changed before staging: {output.path}")

    flags = (
        os.O_WRONLY
        | os.O_CREAT
        | os.O_EXCL
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    descriptor: int | None = None
    temporary_name = ""
    for _ in range(16):
        temporary_name = f".ritournelle-stage-{secrets.token_hex(8)}"
        try:
            descriptor = os.open(temporary_name, flags, output.mode, dir_fd=parent)
        except FileExistsError:
            continue
        break
    if descriptor is None:
        raise OSError(f"could not stage Ritournelle output: {output.path}")
    try:
        with os.fdopen(descriptor, "wb") as stream:
            os.fchmod(stream.fileno(), output.mode)
            stream.write(output.content)
            stream.flush()
            os.fsync(stream.fileno())
            temporary_stat = os.fstat(stream.fileno())
    except BaseException:
        try:
            os.unlink(temporary_name, dir_fd=parent)
        except OSError:
            pass
        raise
    return StagedOutput(
        output=output,
        parent=parent,
        parent_path=path.parent,
        temporary_name=temporary_name,
        temporary_stat=temporary_stat,
    )


def _link_staged_output(item: StagedOutput) -> None:
    destination_name = Path(item.output.path).name
    os.link(
        item.temporary_name,
        destination_name,
        src_dir_fd=item.parent,
        dst_dir_fd=item.parent,
        follow_symlinks=False,
    )


def _remove_created_directories(repo: Path, created_dirs: list[CreatedDirectory]) -> None:
    for created in reversed(created_dirs):
        parent, status = _open_output_parent(created.root or repo, created.path, create=False)
        if parent is None or status != "ok":
            continue
        try:
            current = _entry_stat(parent, created.path.name)
            if (
                current is not None
                and stat.S_ISDIR(current.st_mode)
                and _same_inode(current, created.metadata)
            ):
                os.rmdir(created.path.name, dir_fd=parent)
                os.fsync(parent)
        except OSError:
            pass
        finally:
            os.close(parent)


def _verify_staged_outputs(
    repo: Path,
    staged: list[StagedOutput],
    *,
    phase: str,
) -> None:
    """Verify every destination and retained stage inode at one transaction gate."""

    for item in staged:
        output = item.output
        root = output.root or repo
        if not _output_parent_matches_path(root, root / output.path, item.parent):
            raise OSError(f"destination parent changed {phase}: {output.path}")
        if (
            _entry_state(
                item.parent,
                Path(output.path).name,
                output.content,
                required_mode=output.required_existing_mode,
            )
            != "identical"
        ):
            raise OSError(f"Ritournelle output changed {phase}: {output.path}")
        temporary = _entry_stat(item.parent, item.temporary_name)
        if temporary is None or not _same_inode(temporary, item.temporary_stat):
            raise OSError(f"Ritournelle staged output changed {phase}: {output.path}")


def _acquire_transaction_lock(repo: Path) -> int:
    """Acquire the cooperative repository lock for one apply transaction."""

    if fcntl is None:
        raise OSError("Ritournelle output transactions require POSIX file locking")
    lock_path_text = _git_text(
        repo,
        "rev-parse",
        "--path-format=absolute",
        "--git-path",
        "speculoos-ritournelle-project-init.lock",
    )
    if not lock_path_text:
        raise OSError("Ritournelle transaction lock path is unavailable")
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_CLOEXEC", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(lock_path_text, flags, 0o600)
    try:
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode):
            raise OSError("Ritournelle transaction lock is not a regular file")
    except OSError:
        os.close(descriptor)
        raise
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(descriptor)
        raise OSError("another Ritournelle project-init transaction is active") from None
    except OSError:
        os.close(descriptor)
        raise
    return descriptor


def _verify_transaction_success(
    repo: Path,
    staged: list[StagedOutput],
    validate_apply_state: Callable[[], list[str]] | None,
) -> None:
    """Run the terminal gate over both repository state and every output leaf."""

    if validate_apply_state is not None:
        validation_blockers = validate_apply_state()
        if validation_blockers:
            raise OSError(
                "Ritournelle apply state changed during terminal transaction verification: "
                + "; ".join(validation_blockers)
            )
    _verify_staged_outputs(repo, staged, phase="during terminal transaction verification")


def _transactional_create_outputs(
    repo: Path,
    outputs: list[TransactionOutput],
    *,
    validate_apply_state: Callable[[], list[str]] | None = None,
) -> tuple[list[str], list[str]]:
    """Create a complete output set without overwrites and roll back partial links."""

    if not _descriptor_transaction_supported():
        return [], [
            "Ritournelle output transaction requires no-follow directory descriptor support"
        ]

    repo = Path(os.path.abspath(repo))
    staged: list[StagedOutput] = []
    parents: dict[str, int] = {}
    created_dirs: list[CreatedDirectory] = []
    blockers: list[str] = []
    committed_paths: list[str] | None = None
    transaction_lock: int | None = None
    try:
        # Every project-init apply takes the same repository-owned lock before
        # its first state read and holds it through the terminal proof. This
        # supplies the cooperative synchronization boundary between exact
        # source state and output leaves across both filesystem roots.
        transaction_lock = _acquire_transaction_lock(repo)
        for output in outputs:
            staged.append(_stage_output(repo, output, parents, created_dirs))

        if validate_apply_state is not None:
            validation_blockers = validate_apply_state()
            if validation_blockers:
                raise OSError(
                    "Ritournelle apply state changed before output commit: "
                    + "; ".join(validation_blockers)
                )

        for item in staged:
            output = item.output
            destination_name = Path(output.path).name
            root = output.root or repo
            if not _output_parent_matches_path(root, root / output.path, item.parent):
                raise OSError(f"destination parent changed before creation: {output.path}")
            state = _entry_state(
                item.parent,
                destination_name,
                output.content,
                required_mode=output.required_existing_mode,
            )
            if state == "identical":
                continue
            if state != "missing":
                raise _destination_error(output.path, state)
            try:
                # Both names are resolved inside the same held, no-follow
                # directory descriptor, so a pathname-level parent swap cannot
                # redirect creation outside the verified repository parent.
                _link_staged_output(item)
            except FileExistsError:
                current = _entry_stat(item.parent, destination_name)
                if current is not None and _same_inode(current, item.temporary_stat):
                    item.created = True
                    item.created_stat = current
                    continue
                state = _entry_state(
                    item.parent,
                    destination_name,
                    output.content,
                    required_mode=output.required_existing_mode,
                )
                if state != "identical":
                    raise _destination_error(output.path, state) from None
            except OSError:
                current = _entry_stat(item.parent, destination_name)
                if current is not None and _same_inode(current, item.temporary_stat):
                    item.created = True
                    item.created_stat = current
                raise
            else:
                item.created = True
                item.created_stat = _entry_stat(item.parent, destination_name)
                if item.created_stat is None or not _same_inode(
                    item.created_stat, item.temporary_stat
                ):
                    raise OSError(f"indeterminate Ritournelle output creation: {output.path}")

        _verify_staged_outputs(repo, staged, phase="before final apply-state verification")

        if validate_apply_state is not None:
            validation_blockers = validate_apply_state()
            if validation_blockers:
                raise OSError(
                    "Ritournelle apply state changed during output commit: "
                    + "; ".join(validation_blockers)
                )

        # The final exact-source gate runs arbitrary descriptor and Git reads.
        # Recheck every destination afterward so a leaf replacement interleaved
        # with that gate cannot turn a modified output set into success. Then
        # repeat the source gate and destination proof one more time so neither
        # guarded state can be the last
        # unverified mutation surface before success is reported.
        _verify_staged_outputs(repo, staged, phase="after final apply-state verification")

        if validate_apply_state is not None:
            validation_blockers = validate_apply_state()
            if validation_blockers:
                raise OSError(
                    "Ritournelle apply state changed after final output verification: "
                    + "; ".join(validation_blockers)
                )

        _verify_staged_outputs(repo, staged, phase="after final apply-state verification")

        # Treat repository state and destination integrity as one terminal
        # gate.  In particular, destination verification must follow the
        # exact-source reads because those reads are an interleaving point at
        # which another actor could otherwise replace an output leaf.
        _verify_transaction_success(repo, staged, validate_apply_state)
        # Decide transaction success while the repository lock is still held;
        # releasing it below is after this transaction's linearization point.
        committed_paths = [item.output.path for item in staged if item.created]
    except (OSError, ValueError) as exc:
        rollback_incomplete: list[str] = []
        for item in reversed(staged):
            if not item.created:
                continue
            destination_name = Path(item.output.path).name
            current = _entry_stat(item.parent, destination_name)
            if current is None:
                continue
            expected = item.created_stat or item.temporary_stat
            if _same_inode(current, expected):
                try:
                    os.unlink(destination_name, dir_fd=item.parent)
                    os.fsync(item.parent)
                except OSError:
                    rollback_incomplete.append(item.output.path)
            else:
                rollback_incomplete.append(item.output.path)
        blockers.append(f"Ritournelle output transaction failed: {exc}")
        if rollback_incomplete:
            blockers.append(
                "Ritournelle output rollback could not prove cleanup for: "
                + ", ".join(sorted(rollback_incomplete))
            )
    finally:
        for item in staged:
            temporary = _entry_stat(item.parent, item.temporary_name)
            if temporary is None or not _same_inode(temporary, item.temporary_stat):
                continue
            try:
                os.unlink(item.temporary_name, dir_fd=item.parent)
            except OSError:
                pass
        for parent in parents.values():
            os.close(parent)
        if blockers:
            _remove_created_directories(repo, created_dirs)
        if transaction_lock is not None:
            if fcntl is not None:
                fcntl.flock(transaction_lock, fcntl.LOCK_UN)
            os.close(transaction_lock)

    if blockers:
        return [], blockers
    if committed_paths is None:
        return [], ["Ritournelle output transaction did not reach its commit boundary"]
    return committed_paths, []


def _project_init_apply_state_blockers(
    repo: Path,
    fresque: SourceBinding,
    feuilleton: SourceBinding,
    head_sha: str,
) -> list[str]:
    """Revalidate the exact committed project sources."""

    blockers: list[str] = []
    checks: list[dict[str, str]] = []
    bindings = (fresque, feuilleton)

    def load_bound_sources() -> None:
        for binding in bindings:
            fresh = _load_exact_head_source(
                repo,
                binding.kind,
                binding.path,
                head_sha,
                binding.blob_sha,
                blockers,
                checks,
            )
            if fresh is not None and fresh.sha256 != binding.sha256:
                blockers.append(f"stale {binding.kind.title()} source SHA-256")

    fresh_head = _git_text(repo, "rev-parse", "HEAD")
    if fresh_head != head_sha:
        blockers.append(f"stale source HEAD: expected {head_sha}, found {fresh_head}")
    else:
        load_bound_sources()

    # The first pass can itself race after reading one source. A terminal pass
    # establishes a new linearization point after both reads, followed by exact
    # HEAD and index-entry checks so a commit or staged drift cannot hide in the
    # gap between source descriptors.
    if not blockers:
        terminal_head = _git_text(repo, "rev-parse", "HEAD")
        if terminal_head != head_sha:
            blockers.append(
                f"stale source HEAD at final apply gate: expected {head_sha}, "
                f"found {terminal_head}"
            )
        else:
            load_bound_sources()
            final_head = _git_text(repo, "rev-parse", "HEAD")
            if final_head != head_sha:
                blockers.append(
                    f"stale source HEAD at final apply gate: expected {head_sha}, "
                    f"found {final_head}"
                )
            for binding in bindings:
                final_index = _git_index_entry(repo, binding.path)
                if final_index is None or final_index[1] != binding.blob_sha:
                    blockers.append(
                        f"{binding.kind} source index entry changed at final apply gate: "
                        f"{binding.path}"
                    )
            end_head = _git_text(repo, "rev-parse", "HEAD")
            if end_head != head_sha:
                blockers.append(
                    f"stale source HEAD at terminal apply gate: expected {head_sha}, "
                    f"found {end_head}"
                )
    return blockers


def collect_project_init(args: Namespace) -> dict[str, Any]:
    """Plan or explicitly apply one deterministic project initialization."""

    status = collect_status(
        getattr(args, "repo", "."),
        getattr(args, "base", "dev"),
        getattr(args, "repo_slug", None),
    )
    repo = Path(status["repo"])
    facts: dict[str, Any] = dict(status["facts"])
    warnings = list(status["warnings"])
    blockers = list(status["blockers"])
    checks: list[dict[str, str]] = list(status["checks"])
    apply = bool(getattr(args, "apply", False))
    confirmation = _text(getattr(args, "confirmation", None))
    requested_base = _text(getattr(args, "base", "dev"))
    if requested_base != "dev":
        blockers.append("ritournelle project-init supports feature_to_dev delivery only")
        checks.append(_check("ritournelle_delivery_base", "blocked", requested_base or "missing"))
    else:
        checks.append(_check("ritournelle_delivery_base", "passed", "dev"))

    head_sha = _git_text(repo, "rev-parse", "HEAD")
    expected_head = _text(getattr(args, "expected_head", None))
    if not head_sha:
        blockers.append("ritournelle project-init requires a readable repository HEAD")
        checks.append(_check("ritournelle_source_head", "blocked", "missing"))
    elif expected_head and expected_head != head_sha:
        blockers.append(f"stale source HEAD: expected {expected_head}, found {head_sha}")
        checks.append(_check("ritournelle_source_head", "blocked", head_sha))
    else:
        checks.append(_check("ritournelle_source_head", "passed", head_sha))

    fresque: SourceBinding | None = None
    feuilleton: SourceBinding | None = None
    if head_sha:
        fresque = _load_exact_head_source(
            repo,
            "fresque",
            getattr(args, "fresque_file", None),
            head_sha,
            _text(getattr(args, "expected_fresque_blob", None)) or None,
            blockers,
            checks,
        )
        feuilleton = _load_exact_head_source(
            repo,
            "feuilleton",
            getattr(args, "feuilleton_file", None),
            head_sha,
            _text(getattr(args, "expected_feuilleton_blob", None)) or None,
            blockers,
            checks,
        )

    contracts: list[MaterializedContract] = []
    journal_path = ""
    journal_fs_path: Path | None = None
    journal_payload: dict[str, Any] | None = None
    journal_content = b""
    journal_sha256 = ""
    plan_sha256 = ""
    if fresque is not None and feuilleton is not None and head_sha:
        bindings = _validate_project_binding(fresque, feuilleton, blockers, checks)
        project_id = _text(fresque.payload.get("id"))
        if not ID_RE.fullmatch(project_id):
            blockers.append("Ritournelle project id must be slug-safe")
        source_payload = {
            "head_sha": head_sha,
            "fresque": fresque.public(),
            "feuilleton": feuilleton.public(),
        }
        episode_task_ids = {
            _text(episode.get("id")): _text(episode.get("task_id"))
            for _, episode in bindings
        }
        for task, episode in bindings:
            payload = _build_task_contract(
                project_id,
                task,
                episode,
                episode_task_ids,
                head_sha,
                source_payload,
            )
            contract_errors = validate_task_contract(payload)
            if contract_errors:
                blockers.extend(
                    f"task contract {payload.get('id', 'unknown')}: {message}"
                    for message in contract_errors
                )
                continue
            content = task_contract_bytes(payload)
            task_id = _text(payload.get("id"))
            contracts.append(
                MaterializedContract(
                    task_id=task_id,
                    episode_id=_text(payload.get("episode_id")),
                    path=(TASK_CONTRACT_ROOT / project_id / f"{task_id}.yaml").as_posix(),
                    payload=payload,
                    content=content,
                    sha256=hashlib.sha256(content).hexdigest(),
                )
            )
        if len(contracts) != len(bindings):
            blockers.append("not every episode produced a valid task contract")
        contract_summaries = [contract.summary() for contract in contracts]
        plan_payload = {
            "schema_version": PROJECT_SCHEMA_VERSION,
            "project_id": project_id,
            "source": source_payload,
            "task_contracts": contract_summaries,
        }
        plan_sha256 = canonical_payload_sha256(plan_payload)
        journal_path = _journal_logical_path(project_id)
        journal_fs_path = _git_private_path(repo, JOURNAL_PRIVATE_ROOT / project_id / "journal.json")
        if journal_fs_path is None or _git_private_root(repo) is None:
            blockers.append("Git-private Ritournelle journal path is unavailable")
        journal_payload = {
            "schema_version": PROJECT_SCHEMA_VERSION,
            "kind": PROJECT_KIND,
            "id": project_id,
            "task_id": fresque.payload.get("task_id"),
            "status": "initialized",
            "orchestration": dict(fresque.payload.get("orchestration", {})),
            "source": source_payload,
            "task_contracts": contract_summaries,
            "journal": {
                "schema_version": PROJECT_SCHEMA_VERSION,
                "kind": JOURNAL_KIND,
                "events": [
                    {
                        "sequence": 1,
                        "event": "project_initialized",
                        "plan_sha256": plan_sha256,
                    }
                ],
            },
            "ready_state": {"status": "ready"},
            "safety_boundary": {
                "repo_local_files_only": True,
                "executor_spawned": False,
                "branch_created": False,
                "push_performed": False,
                "pull_request_opened": False,
                "review_requested": False,
                "merge_performed": False,
                "release_performed": False,
                "external_write_performed": False,
            },
        }
        project_validation = validate_artifact(journal_payload, PROJECT_KIND)
        if project_validation["blockers"]:
            blockers.extend(
                f"Ritournelle project journal: {message}"
                for message in project_validation["blockers"]
            )
        journal_content = _serialize_json(journal_payload)
        journal_sha256 = hashlib.sha256(journal_content).hexdigest()

    facts.update(
        {
            "ritournelle_mode": "apply" if apply else "dry-run",
            "source_head_sha": head_sha or "missing",
            "fresque_blob_sha": fresque.blob_sha if fresque else "missing",
            "feuilleton_blob_sha": feuilleton.blob_sha if feuilleton else "missing",
            "task_contract_count": len(contracts),
            "project_plan_sha256": plan_sha256 or "missing",
            "confirmation_required": plan_sha256 or "unavailable",
            "journal_path": journal_path or "unavailable",
            "executor_spawned": False,
            "git_branch_created": False,
            "push_performed": False,
            "pull_request_opened": False,
            "review_requested": False,
            "merge_performed": False,
            "release_performed": False,
            "external_write_performed": False,
        }
    )

    if apply and plan_sha256:
        if confirmation != plan_sha256:
            blockers.append("--apply requires --confirm with the exact dry-run project_plan_sha256")
            checks.append(_check("ritournelle_apply_confirmation", "blocked", "missing or stale"))
        else:
            checks.append(_check("ritournelle_apply_confirmation", "passed", plan_sha256))
    elif apply:
        blockers.append("--apply cannot proceed without a valid deterministic project plan")
        checks.append(_check("ritournelle_apply_confirmation", "blocked", "plan unavailable"))
    elif confirmation:
        warnings.append("--confirm is ignored unless --apply is supplied")

    if not blockers and journal_path and journal_fs_path is not None:
        for contract in contracts:
            _preflight_destination(repo, contract.path, contract.content, blockers)
        _preflight_destination(
            _git_private_root(repo),
            str(journal_fs_path.relative_to(_git_private_root(repo))),
            journal_content,
            blockers,
            required_mode=0o600,
        )
        checks.append(_check("ritournelle_private_journal", "passed", journal_path))

    written: list[str] = []
    if apply and not blockers and fresque is not None and feuilleton is not None and head_sha and journal_fs_path is not None:
        def validate_apply_state() -> list[str]:
            return _project_init_apply_state_blockers(
                repo,
                fresque,
                feuilleton,
                head_sha,
            )

        # Re-read both exact-HEAD blobs before staging. The transaction repeats
        # this gate immediately before linking
        # outputs and after final output verification so any drift rolls back.
        fresh_blockers = validate_apply_state()
        if fresh_blockers:
            blockers.extend(fresh_blockers)
            checks.append(_check("ritournelle_apply_state_recheck", "blocked", "state changed"))
        else:
            checks.append(_check("ritournelle_apply_state_recheck", "passed", head_sha))
            outputs = [
                TransactionOutput(path=contract.path, content=contract.content, mode=0o644)
                for contract in contracts
            ]
            outputs.append(
                TransactionOutput(
                    path=str(journal_fs_path.relative_to(_git_private_root(repo))),
                    content=journal_content,
                    mode=0o600,
                    required_existing_mode=0o600,
                    root=_git_private_root(repo),
                )
            )
            written, transaction_blockers = _transactional_create_outputs(
                repo,
                outputs,
                validate_apply_state=validate_apply_state,
            )
            if not transaction_blockers:
                private_relative = str(journal_fs_path.relative_to(_git_private_root(repo)))
                written = [journal_path if item == private_relative else item for item in written]
            if transaction_blockers:
                blockers.extend(transaction_blockers)
                checks.append(
                    _check("ritournelle_output_transaction", "blocked", "rolled back")
                )
            else:
                checks.extend(
                    [
                        _check("ritournelle_final_apply_state", "passed", head_sha),
                        _check("ritournelle_output_transaction", "passed", str(len(written))),
                    ]
                )

    facts["files_written"] = len(written)
    facts["write_result"] = "applied" if apply and not blockers else "none"
    facts["journal_sha256"] = journal_sha256 or "missing"
    checks.append(
        _check(
            "ritournelle_write_boundary",
            "passed" if not blockers else "blocked",
            "task contracts and Git-private journal only" if apply else "dry-run; no files written",
        )
    )
    return {
        "command": "ritournelle project-init",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
        "task_contracts": [contract.summary(include_content=True) for contract in contracts],
        "project_journal": {
            "path": journal_path,
            "sha256": journal_sha256,
            "payload": journal_payload,
            "json": journal_content.decode("utf-8") if journal_content else "",
        },
        "written": written,
    }


def project_init_command(args: Namespace) -> int:
    report = collect_project_init(args)
    emit_report(report, bool(getattr(args, "json", False)))
    return 1 if report["blockers"] else 0


@dataclass(frozen=True)
class SelectedTask:
    """One immutable task binding selected by the reducer."""

    task_id: str
    episode_id: str
    contract_sha256: str
    base_branch: str
    head_branch: str


@dataclass(frozen=True)
class ActiveLease:
    """One reducer lease binding a caller-supplied coordination label to one task."""

    lease_id: str
    owner: str
    expires_at: int
    task_id: str


@dataclass
class ReducerState:
    """Replayed reducer state reconstructed from the append-only journal."""

    plan_sha256: str = ""
    paused: bool = False
    cancelled: bool = False
    manual_gate: str | None = None
    selected_task: SelectedTask | None = None
    completed_task_ids: list[str] = field(default_factory=list)
    lease_released_task_id: str | None = None
    lease: ActiveLease | None = None
    transition_count: int = 0
    last_sequence: int = 0
    stop_reason: str | None = None

    def fingerprint(self) -> str:
        payload: dict[str, Any] = {
            "plan_sha256": self.plan_sha256,
            "paused": self.paused,
            "cancelled": self.cancelled,
            "manual_gate": self.manual_gate,
            "completed_task_ids": self.completed_task_ids,
            "lease_released_task_id": self.lease_released_task_id,
            "transition_count": self.transition_count,
            "last_sequence": self.last_sequence,
            "stop_reason": self.stop_reason,
        }
        if self.selected_task is not None:
            payload["selected_task"] = {
                "task_id": self.selected_task.task_id,
                "episode_id": self.selected_task.episode_id,
                "contract_sha256": self.selected_task.contract_sha256,
                "base_branch": self.selected_task.base_branch,
                "head_branch": self.selected_task.head_branch,
            }
        if self.lease is not None:
            payload["lease"] = {
                "lease_id": self.lease.lease_id,
                "owner": self.lease.owner,
                "expires_at": self.lease.expires_at,
                "task_id": self.lease.task_id,
            }
        return canonical_payload_sha256(payload)


def _is_sha256_digest(value: object) -> bool:
    text = _text(value)
    return len(text) == 64 and all(character in "0123456789abcdef" for character in text)


def _read_private_journal_bytes(repo: Path, project_id: str, blockers: list[str]) -> bytes | None:
    journal_fs_path = _git_private_path(repo, JOURNAL_PRIVATE_ROOT / project_id / "journal.json")
    private_root = _git_private_root(repo)
    if journal_fs_path is None or private_root is None or not journal_fs_path.is_file():
        blockers.append("Ritournelle private journal is missing or unavailable")
        return None
    parent, status = _open_output_parent(private_root, journal_fs_path, create=False)
    if parent is None or status != "ok":
        blockers.append("Ritournelle private journal parent is unsafe")
        return None
    try:
        if not _output_parent_matches_path(private_root, journal_fs_path, parent):
            blockers.append("Ritournelle private journal parent changed before read")
            return None
        current = os.stat(journal_fs_path.name, dir_fd=parent, follow_symlinks=False)
        if not stat.S_ISREG(current.st_mode):
            blockers.append("Ritournelle private journal is not a stable regular file")
            return None
        if stat.S_IMODE(current.st_mode) != 0o600:
            blockers.append("Ritournelle private journal must be mode 0600")
            return None
        flags = (
            os.O_RDONLY
            | getattr(os, "O_NONBLOCK", 0)
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_CLOEXEC", 0)
        )
        descriptor = os.open(journal_fs_path.name, flags, dir_fd=parent)
        try:
            chunks: list[bytes] = []
            while True:
                chunk = os.read(descriptor, 65_536)
                if not chunk:
                    break
                chunks.append(chunk)
            return b"".join(chunks)
        finally:
            os.close(descriptor)
    finally:
        os.close(parent)


def _load_project_envelope(
    repo: Path,
    project_id: str,
    blockers: list[str],
) -> tuple[dict[str, Any], bytes] | None:
    raw = _read_private_journal_bytes(repo, project_id, blockers)
    if raw is None:
        return None
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        blockers.append("Ritournelle private journal must be valid UTF-8 JSON")
        return None
    if not isinstance(payload, dict):
        blockers.append("Ritournelle private journal must contain a JSON object")
        return None
    if _text(payload.get("kind")) != PROJECT_KIND:
        blockers.append(f"Ritournelle private journal kind must be {PROJECT_KIND}")
    if _text(payload.get("id")) != project_id:
        blockers.append("Ritournelle private journal project id does not match --project-id")
    journal = payload.get("journal")
    if not isinstance(journal, dict):
        blockers.append("Ritournelle private journal envelope must include journal")
    if blockers:
        return None
    return payload, raw


def _validate_journal_event_shape(event: dict[str, Any], sequence: int, blockers: list[str]) -> str:
    if event.get("sequence") != sequence:
        blockers.append(f"ritournelle journal event {sequence} has out-of-order sequence")
        return ""
    event_type = _text(event.get("event"))
    if event_type not in REDUCER_EVENT_TYPES:
        blockers.append(f"ritournelle journal event {sequence} has unknown event type")
        return ""
    if event_type == "project_initialized":
        if not _is_sha256_digest(event.get("plan_sha256")):
            blockers.append(f"ritournelle journal event {sequence} plan_sha256 must be lowercase SHA-256")
    elif event_type == "task_selected":
        task_id = _text(event.get("task_id"))
        episode_id = _text(event.get("episode_id"))
        for key in ("task_id", "episode_id", "contract_sha256", "base_branch", "head_branch"):
            if not _text(event.get(key)):
                blockers.append(f"ritournelle journal event {sequence} missing {key}")
        if not ID_RE.fullmatch(task_id) or not ID_RE.fullmatch(episode_id):
            blockers.append(f"ritournelle journal event {sequence} task or episode id is invalid")
        if _text(event.get("base_branch")) != "dev":
            blockers.append(f"ritournelle journal event {sequence} base_branch must be dev")
        if _text(event.get("head_branch")) != f"speculoos/{task_id}":
            blockers.append(f"ritournelle journal event {sequence} head_branch binding is invalid")
        if not _is_sha256_digest(event.get("contract_sha256")):
            blockers.append(f"ritournelle journal event {sequence} contract_sha256 must be lowercase SHA-256")
    elif event_type == "task_completed":
        if not _text(event.get("task_id")):
            blockers.append(f"ritournelle journal event {sequence} missing task_id")
    elif event_type == "lease_acquired":
        for key in ("lease_id", "owner", "task_id"):
            if not _text(event.get(key)):
                blockers.append(f"ritournelle journal event {sequence} missing {key}")
        expires_at = event.get("expires_at")
        if type(expires_at) is not int or expires_at < 0:
            blockers.append(f"ritournelle journal event {sequence} expires_at must be a non-negative integer")
    elif event_type == "lease_released":
        for key in ("lease_id", "owner", "reason"):
            if not _text(event.get(key)):
                blockers.append(f"ritournelle journal event {sequence} missing {key}")
    elif event_type in {"pause_set", "cancel_set"}:
        if not _text(event.get("reason")):
            blockers.append(f"ritournelle journal event {sequence} missing reason")
    elif event_type == "manual_gate_set":
        for key in ("gate", "detail"):
            if not _text(event.get(key)):
                blockers.append(f"ritournelle journal event {sequence} missing {key}")
    elif event_type == "manual_gate_cleared":
        if not _text(event.get("gate")):
            blockers.append(f"ritournelle journal event {sequence} missing gate")
    return event_type


def _apply_journal_event(state: ReducerState, event: dict[str, Any], event_type: str) -> None:
    state.last_sequence = int(event.get("sequence", state.last_sequence))
    if event_type == "project_initialized":
        state.plan_sha256 = _text(event.get("plan_sha256"))
        return
    state.transition_count += 1
    if event_type == "task_selected":
        state.selected_task = SelectedTask(
            task_id=_text(event.get("task_id")),
            episode_id=_text(event.get("episode_id")),
            contract_sha256=_text(event.get("contract_sha256")),
            base_branch=_text(event.get("base_branch")),
            head_branch=_text(event.get("head_branch")),
        )
        state.lease_released_task_id = None
        state.lease = None
    elif event_type == "task_completed":
        task_id = _text(event.get("task_id"))
        if task_id and task_id not in state.completed_task_ids:
            state.completed_task_ids.append(task_id)
        state.selected_task = None
        state.lease_released_task_id = None
    elif event_type == "lease_acquired":
        state.lease = ActiveLease(
            lease_id=_text(event.get("lease_id")),
            owner=_text(event.get("owner")),
            expires_at=int(event.get("expires_at", 0)),
            task_id=_text(event.get("task_id")),
        )
        state.lease_released_task_id = None
    elif event_type == "lease_released":
        if state.lease is not None and state.lease.lease_id == _text(event.get("lease_id")):
            state.lease_released_task_id = state.lease.task_id
            state.lease = None
    elif event_type == "pause_set":
        state.paused = True
    elif event_type == "pause_cleared":
        state.paused = False
    elif event_type == "cancel_set":
        state.cancelled = True
        state.stop_reason = _text(event.get("reason")) or "cancelled"
    elif event_type == "manual_gate_set":
        state.manual_gate = _text(event.get("gate"))
    elif event_type == "manual_gate_cleared":
        if state.manual_gate == _text(event.get("gate")):
            state.manual_gate = None


def _replay_transition_blockers(
    state: ReducerState,
    event: dict[str, Any],
    event_type: str,
    sequence: int,
) -> list[str]:
    errors: list[str] = []
    if sequence == 1:
        return errors
    if event_type == "project_initialized":
        errors.append("project_initialized is only legal as the first journal event")
        return errors
    if state.cancelled:
        errors.append(f"ritournelle journal event {sequence} is illegal after cancellation")
        return errors
    if event_type == "task_selected":
        task_id = _text(event.get("task_id"))
        if (
            not state.plan_sha256
            or state.selected_task is not None
            or task_id in state.completed_task_ids
        ):
            errors.append(f"ritournelle journal event {sequence} task_selected is not legal in the current state")
        if state.paused or state.manual_gate:
            errors.append(f"ritournelle journal event {sequence} task_selected bypasses a control stop")
    elif event_type == "task_completed":
        task_id = _text(event.get("task_id"))
        if (
            state.selected_task is None
            or state.lease is not None
            or state.lease_released_task_id != state.selected_task.task_id
            or task_id != state.selected_task.task_id
        ):
            errors.append(f"ritournelle journal event {sequence} task_completed is not legal in the current state")
        if state.paused or state.manual_gate:
            errors.append(f"ritournelle journal event {sequence} task_completed bypasses a control stop")
    elif event_type == "lease_acquired":
        if state.selected_task is None or state.lease is not None:
            errors.append(f"ritournelle journal event {sequence} lease_acquired is not legal in the current state")
        elif _text(event.get("task_id")) != state.selected_task.task_id:
            errors.append(f"ritournelle journal event {sequence} lease task does not match selected task")
        if state.paused or state.manual_gate:
            errors.append(f"ritournelle journal event {sequence} lease_acquired bypasses a control stop")
    elif event_type == "lease_released":
        if state.lease is None:
            errors.append(f"ritournelle journal event {sequence} lease_released has no active lease")
        else:
            if _text(event.get("lease_id")) != state.lease.lease_id:
                errors.append(f"ritournelle journal event {sequence} lease_released does not match the active lease")
            if _text(event.get("owner")) != state.lease.owner:
                errors.append(f"ritournelle journal event {sequence} lease_released owner does not match the active lease")
    elif event_type == "pause_set" and state.paused:
        errors.append(f"ritournelle journal event {sequence} pause_set is not a state transition")
    elif event_type == "pause_cleared" and not state.paused:
        errors.append(f"ritournelle journal event {sequence} pause_cleared has no pause to clear")
    elif event_type == "cancel_set" and state.cancelled:
        errors.append(f"ritournelle journal event {sequence} cancel_set is not a state transition")
    elif event_type == "manual_gate_set" and state.manual_gate is not None:
        errors.append(f"ritournelle journal event {sequence} manual_gate_set overwrites an active gate")
    elif event_type == "manual_gate_cleared" and state.manual_gate != _text(event.get("gate")):
        errors.append(f"ritournelle journal event {sequence} manual_gate_cleared does not match the active gate")
    return errors


def replay_reducer_state(events: list[Any], blockers: list[str]) -> ReducerState:
    state = ReducerState()
    if not events:
        blockers.append("ritournelle journal events must be non-empty")
        return state
    seen_sequences: set[int] = set()
    for index, event in enumerate(events, start=1):
        if not isinstance(event, dict):
            blockers.append(f"ritournelle journal event {index} must be an object")
            continue
        sequence = event.get("sequence")
        if type(sequence) is not int:
            blockers.append(f"ritournelle journal event {index} sequence must be an integer")
            continue
        if sequence in seen_sequences:
            blockers.append(f"ritournelle journal event {index} duplicates sequence {sequence}")
            continue
        seen_sequences.add(sequence)
        event_type = _validate_journal_event_shape(event, sequence, blockers)
        if not event_type:
            continue
        if index == 1 and event_type != "project_initialized":
            blockers.append("ritournelle journal must begin with project_initialized")
        blockers.extend(_replay_transition_blockers(state, event, event_type, sequence))
        _apply_journal_event(state, event, event_type)
    expected = set(range(1, len(events) + 1))
    if seen_sequences != expected:
        blockers.append("ritournelle journal events must use contiguous sequence numbers starting at 1")
    return state


def _resolve_git_base_head(repo: Path, base: str) -> str | None:
    head = _git_text(repo, "rev-parse", "--verify", f"refs/heads/{base}^{{commit}}")
    return head if head and _is_full_git_object_id(head) else None


def _propose_control_transition(
    args: Namespace,
    state: ReducerState,
    *,
    now: int,
) -> dict[str, Any] | None:
    if state.cancelled:
        return None
    if bool(getattr(args, "pause", False)):
        if state.paused:
            return None
        return {"event": "pause_set", "reason": _text(getattr(args, "pause_reason", None)) or "operator_pause"}
    if bool(getattr(args, "clear_pause", False)):
        if not state.paused:
            return None
        return {"event": "pause_cleared"}
    if bool(getattr(args, "cancel", False)):
        if state.cancelled:
            return None
        return {"event": "cancel_set", "reason": _text(getattr(args, "cancel_reason", None)) or "operator_cancel"}
    gate = _text(getattr(args, "set_manual_gate", None))
    if gate:
        if state.manual_gate is not None:
            return None
        return {
            "event": "manual_gate_set",
            "gate": gate,
            "detail": _text(getattr(args, "manual_gate_detail", None)) or "manual gate",
        }
    clear_gate = _text(getattr(args, "clear_manual_gate", None))
    if clear_gate:
        if state.manual_gate != clear_gate:
            return None
        return {"event": "manual_gate_cleared", "gate": clear_gate}
    if bool(getattr(args, "complete_task", False)):
        if (
            state.selected_task is None
            or state.lease is not None
            or state.lease_released_task_id != state.selected_task.task_id
            or state.paused
            or state.manual_gate is not None
        ):
            return None
        return {"event": "task_completed", "task_id": state.selected_task.task_id}
    if bool(getattr(args, "release_lease", False)):
        if state.lease is None or state.lease.owner != _text(getattr(args, "lease_owner", None)):
            return None
        return {
            "event": "lease_released",
            "lease_id": state.lease.lease_id,
            "owner": state.lease.owner,
            "reason": _text(getattr(args, "release_reason", None)) or "operator_release",
        }
    return None


def _propose_automatic_transition(
    repo: Path,
    envelope: dict[str, Any],
    state: ReducerState,
    blockers: list[str],
    *,
    owner: str,
    now: int,
    lease_ttl_seconds: int,
    requested_task_id: str,
) -> dict[str, Any] | None:
    if state.selected_task is None:
        contracts = envelope.get("task_contracts")
        if not isinstance(contracts, list) or not contracts:
            return None
        first = next(
            (
                contract
                for contract in contracts
                if isinstance(contract, dict)
                and _text(contract.get("task_id")) not in state.completed_task_ids
                and (
                    not requested_task_id
                    or _text(contract.get("task_id")) == requested_task_id
                )
            ),
            None,
        )
        if first is None:
            if requested_task_id:
                blockers.append(
                    f"requested task {requested_task_id} is not an eligible declared contract"
                )
            else:
                blockers.append("ritournelle project has completed every declared task contract")
            return None
        summary = _load_task_contract_summary(
            repo,
            _text(envelope.get("id")),
            first,
            blockers,
        )
        if not summary:
            return None
        return {
            "event": "task_selected",
            **summary,
        }
    if state.lease is None and state.lease_released_task_id == state.selected_task.task_id:
        blockers.append("ritournelle task awaits explicit --complete-task after lease release")
        return None
    if state.lease is None:
        lease_binding = canonical_payload_sha256(
            {
                "plan_sha256": state.plan_sha256,
                "task_id": state.selected_task.task_id,
                "owner": owner,
                "transition_sequence": state.transition_count + 1,
            }
        )
        return {
            "event": "lease_acquired",
            "lease_id": lease_binding[:16],
            "owner": owner,
            "expires_at": now + lease_ttl_seconds,
            "task_id": state.selected_task.task_id,
        }
    if state.lease.owner == owner and state.lease.expires_at > now:
        return {
            "event": "lease_released",
            "lease_id": state.lease.lease_id,
            "owner": state.lease.owner,
            "reason": "step_complete",
        }
    return None


def _reconstruct_anchored_plan(
    repo: Path,
    envelope: dict[str, Any],
    blockers: list[str],
) -> dict[str, Any] | None:
    """Rebuild the immutable project plan from source blobs at its recorded commit."""

    source = envelope.get("source")
    if not isinstance(source, dict):
        blockers.append("immutable project plan binding is malformed")
        return None
    head_sha = _text(source.get("head_sha"))
    if not _is_full_git_object_id(head_sha):
        blockers.append("immutable source head binding is malformed")
        return None
    loaded: dict[str, SourceBinding] = {}
    checks: list[dict[str, str]] = []
    for kind in ("fresque", "feuilleton"):
        descriptor = source.get(kind)
        if not isinstance(descriptor, dict):
            blockers.append(f"immutable {kind} source binding is malformed")
            continue
        binding = _load_exact_head_source(
            repo,
            kind,
            descriptor.get("path"),
            head_sha,
            _text(descriptor.get("blob_sha")) or None,
            blockers,
            checks,
        )
        if binding is not None:
            loaded[kind] = binding
    if len(loaded) != 2:
        return None
    fresque = loaded["fresque"]
    feuilleton = loaded["feuilleton"]
    bindings = _validate_project_binding(fresque, feuilleton, blockers, checks)
    project_id = _text(fresque.payload.get("id"))
    if project_id != _text(envelope.get("id")):
        blockers.append("immutable source project id does not match the journal envelope")
        return None
    source_payload = {
        "head_sha": head_sha,
        "fresque": fresque.public(),
        "feuilleton": feuilleton.public(),
    }
    episode_task_ids = {
        _text(episode.get("id")): _text(episode.get("task_id"))
        for _, episode in bindings
    }
    contracts: list[dict[str, Any]] = []
    for task, episode in bindings:
        payload = _build_task_contract(
            project_id, task, episode, episode_task_ids, head_sha, source_payload
        )
        if validate_task_contract(payload):
            blockers.append("recorded source commit does not produce valid task contracts")
            return None
        content = task_contract_bytes(payload)
        task_id = _text(payload.get("id"))
        contracts.append(
            {
                "task_id": task_id,
                "episode_id": _text(payload.get("episode_id")),
                "path": (TASK_CONTRACT_ROOT / project_id / f"{task_id}.yaml").as_posix(),
                "sha256": hashlib.sha256(content).hexdigest(),
            }
        )
    return {
        "schema_version": PROJECT_SCHEMA_VERSION,
        "project_id": project_id,
        "source": source_payload,
        "task_contracts": contracts,
    }


def _reducer_stop_reasons(
    args: Namespace,
    state: ReducerState,
    *,
    owner: str,
    now: int,
    requested_base: str,
    resolved_base_head: str | None,
    repo: Path,
    bound_task_id: str,
    bound_project_id: str,
    envelope: dict[str, Any],
) -> list[str]:
    blockers: list[str] = []
    if bound_project_id and _text(envelope.get("id")) != bound_project_id:
        blockers.append("immutable project binding mismatch")
    source = envelope.get("source")
    contracts = envelope.get("task_contracts")
    source_head = _text(source.get("head_sha")) if isinstance(source, dict) else ""
    anchored_plan = _reconstruct_anchored_plan(repo, envelope, blockers)
    if anchored_plan is None:
        blockers.append("immutable source plan anchor validation failed")
    else:
        expected_plan_sha256 = canonical_payload_sha256(anchored_plan)
        if (
            state.plan_sha256 != expected_plan_sha256
            or source != anchored_plan["source"]
            or contracts != anchored_plan["task_contracts"]
        ):
            blockers.append("immutable source or task-contract plan binding mismatch")
    if bound_task_id and state.selected_task is not None and state.selected_task.task_id != bound_task_id:
        blockers.append("immutable task binding mismatch")
    # Every declared task-contract binding must remain valid before any journal
    # append, including control transitions and first-task selection. Otherwise a
    # tampered unselected contract could coexist with a successful step.
    validated_contracts: list[dict[str, str]] = []
    if isinstance(contracts, list):
        seen_task_ids: set[str] = set()
        project_id = _text(envelope.get("id"))
        for index, contract in enumerate(contracts, start=1):
            if not isinstance(contract, dict):
                blockers.append(f"selected task contract summary {index} is malformed")
                continue
            task_id = _text(contract.get("task_id"))
            if task_id and task_id in seen_task_ids:
                blockers.append(
                    f"selected task contract summary {index} duplicates task_id {task_id}"
                )
            if task_id:
                seen_task_ids.add(task_id)
            summary = _load_task_contract_summary(repo, project_id, contract, blockers)
            if summary:
                validated_contracts.append(summary)
    if state.selected_task is not None:
        expected_selected = next(
            (
                contract
                for contract in validated_contracts
                if contract["task_id"] == state.selected_task.task_id
            ),
            None,
        )
        if expected_selected is None:
            blockers.append("selected task contract summary is missing")
        else:
            actual_selected = {
                "task_id": state.selected_task.task_id,
                "episode_id": state.selected_task.episode_id,
                "contract_sha256": state.selected_task.contract_sha256,
                "base_branch": state.selected_task.base_branch,
                "head_branch": state.selected_task.head_branch,
            }
            if actual_selected != expected_selected:
                blockers.append("selected task binding does not match immutable contract summary")
    if requested_base != "dev":
        blockers.append("ritournelle step supports feature_to_dev delivery only")
    if resolved_base_head != source_head:
        blockers.append(
            "stale base branch: "
            f"expected bound head {source_head or 'missing'}, found {resolved_base_head or 'missing'}"
        )
    if state.cancelled:
        blockers.append("ritournelle reducer is cancelled")
    if state.paused:
        blockers.append("ritournelle reducer is paused")
    if state.manual_gate:
        blockers.append(f"ritournelle reducer manual gate is set: {state.manual_gate}")
    raw_max_transitions = getattr(args, "max_transitions", DEFAULT_MAX_TRANSITIONS)
    max_transitions = int(
        DEFAULT_MAX_TRANSITIONS if raw_max_transitions is None else raw_max_transitions
    )
    if state.transition_count >= max_transitions:
        blockers.append("ritournelle reducer transition limit is exhausted")
    deadline = getattr(args, "deadline_unix", None)
    if isinstance(deadline, int) and now > deadline:
        blockers.append("ritournelle reducer deadline has elapsed")
    if state.lease is not None and state.lease.expires_at <= now:
        blockers.append("ritournelle reducer lease has expired")
    elif (
        state.lease is not None
        and state.lease.owner != owner
        and state.lease.expires_at > now
    ):
        blockers.append(f"ritournelle reducer lease is held by {state.lease.owner}")
    return blockers


def _load_task_contract_summary(
    repo: Path,
    project_id: str,
    contract: dict[str, Any],
    blockers: list[str],
) -> dict[str, str]:
    path = _text(contract.get("path"))
    task_id = _text(contract.get("task_id"))
    episode_id = _text(contract.get("episode_id"))
    contract_sha256 = _text(contract.get("sha256"))
    expected_path = (TASK_CONTRACT_ROOT / project_id / f"{task_id}.yaml").as_posix()
    if (
        not ID_RE.fullmatch(task_id)
        or not ID_RE.fullmatch(episode_id)
        or path != expected_path
        or not _is_sha256_digest(contract_sha256)
    ):
        blockers.append("selected task contract summary is malformed or path-unsafe")
        return {}
    head_branch = f"speculoos/{task_id}"
    base_branch = "dev"
    contract_path = repo / path
    current = repo
    for part in PurePosixPath(path).parts:
        current = current / part
        if current.is_symlink():
            blockers.append("selected task contract path must not traverse a symlink")
            return {}
    try:
        content = contract_path.read_bytes()
    except OSError:
        blockers.append("selected task contract is missing or unreadable")
        return {}
    if hashlib.sha256(content).hexdigest() != contract_sha256:
        blockers.append("selected task contract bytes do not match the immutable digest")
        return {}
    try:
        payload = yaml.safe_load(content.decode("utf-8"))
    except (UnicodeError, yaml.YAMLError):
        payload = None
    if not isinstance(payload, dict) or validate_task_contract(payload):
        blockers.append("selected task contract payload is invalid")
        return {}
    identity = payload.get("identity") if isinstance(payload.get("identity"), dict) else {}
    if _text(payload.get("id")) != task_id or _text(payload.get("episode_id")) != episode_id:
        blockers.append("selected task contract identity does not match the journal summary")
        return {}
    base_branch = _text(payload.get("base_branch")) or base_branch
    head_branch = _text(payload.get("branch")) or _text(identity.get("head_branch")) or head_branch
    if base_branch != "dev" or head_branch != f"speculoos/{task_id}":
        blockers.append("selected task contract base or head branch binding is invalid")
        return {}
    return {
        "task_id": task_id,
        "episode_id": episode_id,
        "contract_sha256": contract_sha256,
        "base_branch": base_branch,
        "head_branch": head_branch,
    }


def _transactional_replace_journal(
    repo: Path,
    project_id: str,
    expected_content: bytes,
    new_content: bytes,
) -> tuple[bool, list[str]]:
    if not _descriptor_transaction_supported():
        return False, ["Ritournelle journal update requires no-follow directory descriptor support"]
    private_root = _git_private_root(repo)
    journal_fs_path = _git_private_path(repo, JOURNAL_PRIVATE_ROOT / project_id / "journal.json")
    if private_root is None or journal_fs_path is None:
        return False, ["Git-private Ritournelle journal path is unavailable"]
    relative = str(journal_fs_path.relative_to(private_root))
    output = TransactionOutput(
        path=relative,
        content=new_content,
        mode=0o600,
        required_existing_mode=0o600,
        root=private_root,
    )
    staged: list[StagedOutput] = []
    parents: dict[str, int] = {}
    created_dirs: list[CreatedDirectory] = []
    blockers: list[str] = []
    transaction_lock: int | None = None
    replaced = False
    try:
        transaction_lock = _acquire_transaction_lock(repo)
        current = _read_private_journal_bytes(repo, project_id, [])
        if current is None:
            raise OSError("Ritournelle private journal is unavailable")
        if current != expected_content:
            raise OSError("Ritournelle private journal changed before apply commit")
        # Keep a private, fsynced copy of the exact prior bytes. The replacement
        # below is atomic; this copy is only needed if post-replace verification
        # discovers that the staged inode was not installed as expected.
        prior_output = TransactionOutput(
            path=relative,
            content=expected_content,
            mode=0o600,
            required_existing_mode=0o600,
            root=private_root,
        )
        prior_item = _stage_output(private_root, prior_output, parents, created_dirs)
        staged.append(prior_item)
        item = _stage_output(private_root, output, parents, created_dirs)
        staged.append(item)
        destination_name = Path(output.path).name
        if not _output_parent_matches_path(private_root, journal_fs_path, item.parent):
            raise OSError("Ritournelle journal parent changed before replace")
        existing_state = _entry_state(
            item.parent,
            destination_name,
            expected_content,
            required_mode=0o600,
        )
        if existing_state != "identical":
            raise OSError("Ritournelle private journal no longer matches the dry-run state")
        os.replace(
            item.temporary_name,
            destination_name,
            src_dir_fd=item.parent,
            dst_dir_fd=item.parent,
        )
        replaced = True
        if (
            _entry_state(
                item.parent,
                destination_name,
                new_content,
                required_mode=0o600,
            )
            != "identical"
        ):
            raise OSError("Ritournelle private journal verification failed after replace")
    except (OSError, ValueError) as exc:
        blockers.append(f"Ritournelle journal update failed: {exc}")
        if replaced and staged:
            prior_item = staged[0]
            item = staged[1]
            destination_name = Path(output.path).name
            current = _entry_stat(item.parent, destination_name)
            if current is not None and _same_inode(current, item.temporary_stat):
                try:
                    os.replace(
                        prior_item.temporary_name,
                        destination_name,
                        src_dir_fd=prior_item.parent,
                        dst_dir_fd=prior_item.parent,
                    )
                except OSError as rollback_error:
                    blockers.append(f"Ritournelle journal rollback failed: {rollback_error}")
            else:
                blockers.append("Ritournelle journal changed during failed replacement; rollback refused")
    finally:
        for item in staged:
            temporary = _entry_stat(item.parent, item.temporary_name)
            if temporary is not None and _same_inode(temporary, item.temporary_stat):
                try:
                    os.unlink(item.temporary_name, dir_fd=item.parent)
                except OSError:
                    pass
        for parent in parents.values():
            os.close(parent)
        if transaction_lock is not None:
            if fcntl is not None:
                fcntl.flock(transaction_lock, fcntl.LOCK_UN)
            os.close(transaction_lock)
    if blockers:
        return False, blockers
    return replaced, []


def collect_reducer_step(args: Namespace) -> dict[str, Any]:
    status = collect_status(
        getattr(args, "repo", "."),
        getattr(args, "base", "dev"),
        getattr(args, "repo_slug", None),
    )
    repo = Path(status["repo"])
    blockers = list(status["blockers"])
    warnings = list(status["warnings"])
    checks: list[dict[str, str]] = list(status["checks"])
    facts: dict[str, Any] = dict(status["facts"])
    apply = bool(getattr(args, "apply", False))
    confirmation = _text(getattr(args, "confirmation", None))
    project_id = _text(getattr(args, "project_id", None))
    bound_task_id = _text(getattr(args, "task_id", None))
    requested_base = _text(getattr(args, "base", "dev")) or "dev"
    owner = _text(getattr(args, "lease_owner", None)) or DEFAULT_LEASE_OWNER
    explicit_now = getattr(args, "now_unix", None)
    now = int(explicit_now if explicit_now is not None else time.time())
    raw_lease_ttl_seconds = getattr(args, "lease_ttl_seconds", DEFAULT_LEASE_TTL_SECONDS)
    lease_ttl_seconds = int(
        DEFAULT_LEASE_TTL_SECONDS if raw_lease_ttl_seconds is None else raw_lease_ttl_seconds
    )
    input_blockers: list[str] = []
    if now < 0:
        input_blockers.append("ritournelle step --now-unix must be non-negative")
    if lease_ttl_seconds <= 0:
        input_blockers.append("ritournelle step --lease-ttl-seconds must be greater than zero")
    facts.update(
        {
            "ritournelle_mode": "apply" if apply else "dry-run",
            "project_id": project_id or "missing",
            "lease_owner": owner,
            "now_unix": now,
        }
    )
    if not project_id or not ID_RE.fullmatch(project_id):
        blockers.append("ritournelle step needs --project-id with a slug-safe project id")

    loaded = _load_project_envelope(repo, project_id, blockers) if project_id else None
    envelope: dict[str, Any] | None = None
    journal_bytes = b""
    if loaded is not None:
        envelope, journal_bytes = loaded

    events: list[Any] = []
    state = ReducerState()
    if envelope is not None:
        journal = envelope.get("journal")
        raw_events = journal.get("events") if isinstance(journal, dict) else None
        if isinstance(raw_events, list):
            events = list(raw_events)
        state = replay_reducer_state(events, blockers)

    resolved_base_head = _resolve_git_base_head(repo, requested_base) if requested_base else None
    stop_blockers = (
        _reducer_stop_reasons(
            args,
            state,
            owner=owner,
            now=now,
            requested_base=requested_base,
            resolved_base_head=resolved_base_head,
            repo=repo,
            bound_task_id=bound_task_id,
            bound_project_id=project_id,
            envelope=envelope or {},
        )
        if envelope is not None
        else []
    )

    proposed: dict[str, Any] | None = None
    control = None if input_blockers else _propose_control_transition(args, state, now=now)
    transition_blockers: list[str] = list(input_blockers)
    if control is not None:
        # Operator controls may clear an operational stop such as a pause or
        # manual gate, but they must never bypass malformed/tampered immutable
        # bindings or a stale base. Keep only those fail-closed invariants here;
        # automatic transitions continue to enforce every stop reason below.
        invariant_markers = (
            "immutable ",
            "selected task contract ",
            "stale base branch:",
            "supports feature_to_dev delivery only",
        )
        transition_blockers = [
            reason for reason in stop_blockers if reason.startswith(invariant_markers)
        ]
        proposed = control
    elif envelope is not None and not transition_blockers:
        transition_blockers = list(stop_blockers)
        if not transition_blockers:
            proposed = _propose_automatic_transition(
                repo,
                envelope,
                state,
                transition_blockers,
                owner=owner,
                now=now,
                lease_ttl_seconds=lease_ttl_seconds,
                requested_task_id=bound_task_id,
            )

    if proposed is None and not transition_blockers and envelope is not None:
        transition_blockers.append("ritournelle step has no eligible typed transition")

    next_sequence = len(events) + 1
    transition_event: dict[str, Any] | None = None
    if proposed and not transition_blockers:
        transition_event = {"sequence": next_sequence, **proposed}

    revised_envelope = deepcopy(envelope) if envelope is not None else None
    revised_content = b""
    step_plan_sha256 = ""

    # A default-clock lease dry-run and its confirmed apply may occur in
    # different seconds. Recover the exact dry-run timestamp from the supplied
    # digest within the lease-confirmation window so confirmation still binds
    # the precise bytes that will be written, without a dry-run side effect.
    if (
        apply
        and confirmation
        and explicit_now is None
        and proposed is not None
        and proposed.get("event") == "lease_acquired"
        and envelope is not None
        and not transition_blockers
    ):
        max_age = min(max(lease_ttl_seconds, 1), 86_400)
        for candidate_now in range(now, now - max_age - 1, -1):
            if candidate_now + lease_ttl_seconds <= now:
                continue
            candidate = dict(proposed)
            candidate["expires_at"] = candidate_now + lease_ttl_seconds
            candidate_event = {"sequence": next_sequence, **candidate}
            candidate_envelope = deepcopy(envelope)
            candidate_journal = candidate_envelope.setdefault("journal", {})
            if not isinstance(candidate_journal, dict):
                break
            candidate_events = list(candidate_journal.get("events", []))
            candidate_events.append(candidate_event)
            candidate_journal["events"] = candidate_events
            candidate_content = _serialize_json(candidate_envelope)
            if hashlib.sha256(candidate_content).hexdigest() == confirmation:
                now = candidate_now
                facts["now_unix"] = now
                proposed = candidate
                transition_event = candidate_event
                break

    if transition_event is not None and revised_envelope is not None:
        journal = revised_envelope.setdefault("journal", {})
        if isinstance(journal, dict):
            journal_events = list(journal.get("events", []))
            journal_events.append(transition_event)
            journal["events"] = journal_events
        revised_content = _serialize_json(revised_envelope)
        step_plan_sha256 = hashlib.sha256(revised_content).hexdigest()

    facts["state_fingerprint"] = state.fingerprint()
    facts["transition_event"] = transition_event.get("event") if transition_event else "none"
    facts["step_plan_sha256"] = step_plan_sha256 or "unavailable"
    facts["confirmation_required"] = step_plan_sha256 or "unavailable"
    facts["journal_path"] = _journal_logical_path(project_id) if project_id else "unavailable"

    if apply and transition_event is not None and step_plan_sha256:
        if confirmation != step_plan_sha256:
            blockers.append("--apply requires --confirm with the exact dry-run step_plan_sha256")
            checks.append(_check("ritournelle_step_confirmation", "blocked", "missing or stale"))
        else:
            checks.append(_check("ritournelle_step_confirmation", "passed", step_plan_sha256))
    elif apply and transition_event is not None:
        blockers.append("--apply cannot proceed without a valid deterministic step plan")
    elif apply and transition_blockers:
        blockers.extend(transition_blockers)
    elif apply:
        blockers.append("ritournelle step has no transition to apply")
    elif confirmation:
        warnings.append("--confirm is ignored unless --apply is supplied")

    if transition_blockers and not apply:
        blockers.extend(transition_blockers)

    written: list[str] = []
    if apply and not blockers and transition_event is not None and revised_content:
        success, transaction_blockers = _transactional_replace_journal(
            repo,
            project_id,
            journal_bytes,
            revised_content,
        )
        if transaction_blockers:
            blockers.extend(transaction_blockers)
            checks.append(_check("ritournelle_step_transaction", "blocked", "rolled back"))
        elif success:
            written.append(_journal_logical_path(project_id))
            checks.append(_check("ritournelle_step_transaction", "passed", transition_event["event"]))
            refreshed = _load_project_envelope(repo, project_id, [])
            if refreshed is not None:
                envelope, _ = refreshed
                journal = envelope.get("journal")
                raw_events = journal.get("events") if isinstance(journal, dict) else []
                state = replay_reducer_state(
                    [dict(item) for item in raw_events if isinstance(item, dict)],
                    [],
                )
            facts["post_state_fingerprint"] = state.fingerprint()
        else:
            blockers.append("ritournelle step journal update did not commit")
            checks.append(_check("ritournelle_step_transaction", "blocked", "no write"))

    facts["files_written"] = len(written)
    facts["write_result"] = "applied" if apply and not blockers and written else "none"
    checks.append(
        _check(
            "ritournelle_step_boundary",
            "passed" if not blockers else "blocked",
            "private journal append only" if apply else "dry-run; no files written",
        )
    )
    return {
        "command": "ritournelle step",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
        "state": {
            "fingerprint": state.fingerprint(),
            "paused": state.paused,
            "cancelled": state.cancelled,
            "manual_gate": state.manual_gate,
            "completed_task_ids": list(state.completed_task_ids),
            "selected_task": None
            if state.selected_task is None
            else {
                "task_id": state.selected_task.task_id,
                "episode_id": state.selected_task.episode_id,
                "contract_sha256": state.selected_task.contract_sha256,
                "base_branch": state.selected_task.base_branch,
                "head_branch": state.selected_task.head_branch,
            },
            "lease": None
            if state.lease is None
            else {
                "lease_id": state.lease.lease_id,
                "owner": state.lease.owner,
                "expires_at": state.lease.expires_at,
                "task_id": state.lease.task_id,
            },
            "transition_count": state.transition_count,
            "last_sequence": state.last_sequence,
        },
        "proposed_transition": transition_event,
        "next_action": (
            "apply with --confirm"
            if transition_event and not apply and not blockers
            else ("wait" if transition_blockers else "none")
        ),
        "written": written,
    }


def reducer_step_command(args: Namespace) -> int:
    report = collect_reducer_step(args)
    emit_report(report, bool(getattr(args, "json", False)))
    return 1 if report["blockers"] else 0


def ritournelle_command(args: Namespace) -> int:
    subcommand = getattr(args, "ritournelle_command", None)
    if subcommand == "project-init":
        return project_init_command(args)
    if subcommand == "step":
        return reducer_step_command(args)
    report = {
        "command": "ritournelle",
        "repo": str(Path(getattr(args, "repo", ".")).resolve()),
        "status": "blocked",
        "facts": {},
        "warnings": [],
        "blockers": ["ritournelle command needs a subcommand such as project-init or step"],
        "checks": [_check("ritournelle_subcommand", "blocked", "missing")],
    }
    emit_report(report, bool(getattr(args, "json", False)))
    return 1
