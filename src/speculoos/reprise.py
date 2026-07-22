"""No-write Reprise fixer-lane planning and verification commands."""

from __future__ import annotations

import os
import re
import shlex
import stat
import subprocess
from argparse import Namespace
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from .artifacts import (
    FIL_ARIANE_RUN_ID_RE,
    HEX40_RE,
    HEX64_RE,
    ID_RE,
    SAFE_ALIAS_RE,
    is_private_ref,
    validate_artifact,
)
from .cockpit_evidence import command_argv_sha256
from .compagnonnage import collect_compagnonnage_verify_run
from .fil_ariane import collect_record_run
from .git_safety import discover_git_context, run_git
from .reporting import emit_report
from .role_models import binding_sha256, canonical_role_bindings, sanitize_binding
from .status import collect_status

SAFE_BRANCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]*$")
SAFE_EVIDENCE_SCHEMES = {"http", "https", "openclaw-private"}
VERIFY_OUTCOMES = {"fixed-pending-verify", "resolved", "accepted-risk", "still-failing"}
SUPPORTED_REVIEWERS = {"mergeguez"}
MAX_EPINGLES_ARTIFACT_BYTES = 1_048_576
SAFE_RUNTIME_STATUSES = {"failed", "not_started", "out_of_scope", "succeeded", "timed_out"}
SAFE_PERMISSION_TIERS = {"read_only", "local_command", "agent_handoff", "manual"}
SAFE_COMPAGNONNAGE_BLOCKERS = {
    "--expected-command-sha256 must be a 64-character lowercase hex digest",
    "--expected-sha256 must be a 64-character lowercase hex digest",
    "--task must be a slug-safe id",
    "cockpit-run evidence SHA-256 does not match --expected-sha256",
    "cockpit-run evidence allowed_paths must be a list",
    "cockpit-run evidence attempt must be a positive integer",
    "cockpit-run evidence changed_files must be a list",
    "cockpit-run evidence cannot resume from its own run_id",
    "cockpit-run evidence command must be a non-empty string list",
    "cockpit-run evidence command does not match declared Reprise validation",
    "cockpit-run evidence duration_ms must be a non-negative integer",
    "cockpit-run evidence executor must be a safe alias",
    "cockpit-run evidence exit_code must be an integer or null",
    "cockpit-run evidence file could not be read",
    "cockpit-run evidence file is missing",
    "cockpit-run evidence kind must be speculoos.cockpit-run",
    "cockpit-run evidence must be valid UTF-8 JSON",
    "cockpit-run evidence must contain a JSON object",
    "cockpit-run evidence must deny worker merge authority",
    "cockpit-run evidence must deny worker publish authority",
    "cockpit-run evidence must not claim process-state restoration",
    "cockpit-run evidence out_of_scope_files must be a list",
    "cockpit-run evidence resume must be an object",
    "cockpit-run evidence resume.from_run_id is invalid",
    "cockpit-run evidence resume.mode must be fresh-rerun",
    "cockpit-run evidence resumable conflicts with status",
    "cockpit-run evidence resumable must be boolean",
    "cockpit-run evidence run_id is invalid",
    "cockpit-run evidence schema_version must be 0.2",
    "cockpit-run evidence status is unsupported",
    "cockpit-run evidence task does not match --task",
    "cockpit-run evidence timed_out conflicts with status",
    "cockpit-run evidence timeout_seconds must be a positive integer",
    "cockpit-run evidence without resume lineage must use attempt 1",
    "cockpit-run evidence exceeds the 1 MiB input limit",
    "cockpit-run failed evidence must have a non-zero exit_code",
    "cockpit-run not_started evidence must have a null exit_code",
    "cockpit-run resume evidence attempt must be at least 2",
    "cockpit-run succeeded evidence must have exit_code 0",
    "cockpit-run timed_out evidence must have a null exit_code",
    "cockpit-run worker_output_role must be evidence",
    "missing --run-evidence",
}


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _list(values: object) -> list[str]:
    if not isinstance(values, list):
        return []
    return [str(value).strip() for value in values if str(value).strip()]


def _items(value: object) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def _artifact_file(repo: Path, file_value: str, task: str) -> Path | None:
    if file_value:
        path = Path(file_value)
        return path if path.is_absolute() else repo / path
    if task:
        return repo / ".speculoos" / "epingles" / f"{task}.yaml"
    return None


def _relative_or_absolute(path: Path | None, repo: Path) -> str:
    if path is None:
        return "missing"
    relative = _repo_relative_path(repo, path)
    if relative is None:
        return "external"
    rendered = relative.as_posix()
    return "unsafe" if any(character in rendered for character in "\r\n\t\\") else rendered


def _path_is_regular_without_symlinks(path: Path) -> bool:
    """Preflight only; descriptor-relative traversal remains authoritative."""

    absolute = Path(os.path.abspath(path))
    current = Path(absolute.anchor)
    try:
        for part in absolute.parts[1:]:
            current /= part
            mode = os.lstat(current).st_mode
            if stat.S_ISLNK(mode):
                return False
        return stat.S_ISREG(os.lstat(absolute).st_mode)
    except OSError:
        return False


def _repo_relative_path(repo: Path, path: Path) -> Path | None:
    try:
        return Path(os.path.abspath(path)).relative_to(repo.resolve())
    except (OSError, ValueError):
        return None


def _open_epingles_parent(path: Path) -> tuple[int | None, str]:
    """Open one absolute parent through no-follow directory descriptors."""

    absolute = Path(os.path.abspath(path))
    if not absolute.anchor or len(absolute.parts) < 2:
        return None, "unsafe"
    if os.open not in os.supports_dir_fd or os.stat not in os.supports_dir_fd:
        return None, "unsupported"
    directory_flags = (
        os.O_RDONLY
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    try:
        current = os.open(absolute.anchor, directory_flags)
    except OSError:
        return None, "unreadable"
    try:
        for part in absolute.parts[1:-1]:
            child = os.open(part, directory_flags, dir_fd=current)
            os.close(current)
            current = child
    except OSError:
        os.close(current)
        return None, "not regular or symlinked"
    return current, "ok"


def _epingles_parent_matches_path(path: Path, parent: int) -> bool:
    current, status = _open_epingles_parent(path)
    if current is None or status != "ok":
        return False
    try:
        return os.path.samestat(os.fstat(parent), os.fstat(current))
    except OSError:
        return False
    finally:
        os.close(current)


def _read_epingles_snapshot(
    path: Path,
    *,
    require_descriptor_traversal: bool = False,
) -> tuple[bytes | None, os.stat_result | None, str]:
    """Read one bounded regular Épingles file through a held parent descriptor."""

    absolute = Path(os.path.abspath(path))
    parent, parent_status = _open_epingles_parent(absolute)
    if parent is None:
        if require_descriptor_traversal or parent_status != "unsupported":
            return None, None, parent_status
        # Descriptor-relative traversal is unavailable on this platform. Keep
        # transition-only planning importable, but confirmed/runtime-bound
        # evidence paths fail closed through ``require_descriptor_traversal``.
        flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)
        try:
            descriptor = os.open(absolute, flags)
            opened = os.fstat(descriptor)
            current = os.lstat(absolute)
            if (
                stat.S_ISLNK(current.st_mode)
                or not stat.S_ISREG(opened.st_mode)
                or not os.path.samestat(opened, current)
            ):
                os.close(descriptor)
                return None, None, "not regular or symlinked"
        except OSError:
            return None, None, "unreadable"
        owns_parent = False
    else:
        flags = (
            os.O_RDONLY
            | getattr(os, "O_NONBLOCK", 0)
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_CLOEXEC", 0)
        )
        try:
            descriptor = os.open(absolute.name, flags, dir_fd=parent)
            opened = os.fstat(descriptor)
            current = os.stat(absolute.name, dir_fd=parent, follow_symlinks=False)
            if (
                not stat.S_ISREG(opened.st_mode)
                or not os.path.samestat(opened, current)
                or not _epingles_parent_matches_path(absolute, parent)
            ):
                os.close(descriptor)
                os.close(parent)
                return None, None, "not regular or symlinked"
        except OSError:
            os.close(parent)
            return None, None, "unreadable"
        owns_parent = True

    try:
        if opened.st_size > MAX_EPINGLES_ARTIFACT_BYTES:
            return None, None, "too large"
        chunks: list[bytes] = []
        total = 0
        while total <= MAX_EPINGLES_ARTIFACT_BYTES:
            chunk = os.read(
                descriptor,
                min(65_536, MAX_EPINGLES_ARTIFACT_BYTES + 1 - total),
            )
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
        if total > MAX_EPINGLES_ARTIFACT_BYTES:
            return None, None, "too large"
        if owns_parent:
            final_entry = os.stat(absolute.name, dir_fd=parent, follow_symlinks=False)
            if (
                not os.path.samestat(opened, os.fstat(descriptor))
                or not os.path.samestat(opened, final_entry)
                or not _epingles_parent_matches_path(absolute, parent)
            ):
                return None, None, "changed during read"
        return b"".join(chunks), opened, "ok"
    except OSError:
        return None, None, "unreadable"
    finally:
        os.close(descriptor)
        if owns_parent:
            os.close(parent)


def _load_committed_epingles_for_runtime(
    repo: Path,
    path: Path | None,
    head_sha: str,
    blockers: list[str],
    checks: list[dict[str, str]],
) -> dict[str, Any] | None:
    """Load runtime-bound Épingles bytes only when they match one exact HEAD."""

    relative = _repo_relative_path(repo, path) if path is not None else None
    if relative is None or path is None:
        blockers.append(
            "reprise verify runtime evidence requires a regular Épingles artifact inside the repository with no symlink components"
        )
        checks.append(
            _check("reprise_runtime_epingles_exact_head", "blocked", "outside repository")
        )
        return None
    if not HEX40_RE.fullmatch(head_sha):
        blockers.append("reprise verify runtime evidence could not capture exact repository HEAD")
        checks.append(_check("reprise_runtime_epingles_exact_head", "blocked", "HEAD unavailable"))
        return None

    if not _path_is_regular_without_symlinks(path):
        blockers.append(
            "reprise verify runtime evidence requires a regular Épingles artifact inside the repository with no symlink components"
        )
        checks.append(
            _check(
                "reprise_runtime_epingles_exact_head",
                "blocked",
                "not regular or symlinked",
            )
        )
        return None

    git_context, git_error = discover_git_context(repo)
    if git_context is None or git_context.root != repo.resolve():
        blockers.append(
            "reprise verify runtime evidence could not anchor Git to the repository"
        )
        checks.append(
            _check(
                "reprise_runtime_epingles_exact_head",
                "blocked",
                "Git context unavailable" if git_error else "repository mismatch",
            )
        )
        return None

    tree_entry = run_git(
        git_context,
        "--literal-pathspecs",
        "ls-tree",
        "-z",
        head_sha,
        "--",
        relative.as_posix(),
        check=False,
        capture_output=True,
    )
    entry = tree_entry.stdout.rstrip(b"\0") if tree_entry.returncode == 0 else b""
    if b"\0" in entry or b"\t" not in entry:
        metadata: list[bytes] = []
        entry_path = b""
    else:
        header, entry_path = entry.split(b"\t", 1)
        metadata = header.split()
    expected_path = relative.as_posix().encode("utf-8")
    if (
        len(metadata) != 3
        or metadata[0] not in {b"100644", b"100755"}
        or metadata[1] != b"blob"
        or entry_path != expected_path
    ):
        blockers.append(
            "reprise verify runtime evidence requires the Épingles artifact committed as a regular file at exact repository HEAD"
        )
        checks.append(
            _check("reprise_runtime_epingles_exact_head", "blocked", "not a regular HEAD blob")
        )
        return None

    object_id = metadata[2].decode("ascii")
    size_result = run_git(
        git_context,
        "cat-file",
        "-s",
        object_id,
        check=False,
        capture_output=True,
        text=True,
    )
    try:
        committed_size = int(size_result.stdout.strip()) if size_result.returncode == 0 else -1
    except ValueError:
        committed_size = -1
    if committed_size < 0:
        blockers.append("reprise verify runtime evidence could not read bounded Épingles bytes from exact repository HEAD")
        checks.append(_check("reprise_runtime_epingles_exact_head", "blocked", "HEAD blob unavailable"))
        return None
    if committed_size > MAX_EPINGLES_ARTIFACT_BYTES:
        blockers.append("reprise verify runtime evidence requires Épingles bytes not exceeding the 1 MiB input limit")
        checks.append(_check("reprise_runtime_epingles_exact_head", "blocked", "HEAD blob too large"))
        return None

    committed = run_git(
        git_context,
        "cat-file",
        "blob",
        object_id,
        check=False,
        capture_output=True,
    )
    if committed.returncode != 0 or len(committed.stdout) != committed_size:
        blockers.append("reprise verify runtime evidence could not read bounded Épingles bytes from exact repository HEAD")
        checks.append(_check("reprise_runtime_epingles_exact_head", "blocked", "HEAD blob unavailable"))
        return None

    current, current_metadata, read_status = _read_epingles_snapshot(
        path,
        require_descriptor_traversal=True,
    )
    if read_status != "ok" or current is None or current_metadata is None:
        blockers.append(
            "reprise verify runtime evidence requires a bounded regular Épingles artifact with no symlink components"
        )
        checks.append(_check("reprise_runtime_epingles_exact_head", "blocked", read_status))
        return None
    expected_executable = metadata[0] == b"100755"
    current_executable = bool(current_metadata.st_mode & stat.S_IXUSR)
    if current_executable != expected_executable:
        blockers.append("reprise verify runtime evidence requires Épingles mode matching exact repository HEAD")
        checks.append(_check("reprise_runtime_epingles_exact_head", "blocked", "worktree mode differs"))
        return None
    if current != committed.stdout:
        blockers.append("reprise verify runtime evidence requires Épingles bytes matching exact repository HEAD")
        checks.append(_check("reprise_runtime_epingles_exact_head", "blocked", "worktree bytes differ"))
        return None

    try:
        payload = yaml.safe_load(committed.stdout.decode("utf-8"))
    except (UnicodeDecodeError, yaml.YAMLError):
        blockers.append("reprise verify runtime Épingles artifact must be valid UTF-8 YAML")
        checks.append(_check("reprise_runtime_epingles_exact_head", "blocked", "invalid YAML"))
        return None
    if not isinstance(payload, dict):
        blockers.append("reprise verify runtime Épingles artifact must contain a mapping")
        checks.append(_check("reprise_runtime_epingles_exact_head", "blocked", "not mapping"))
        return None
    checks.append(_check("reprise_runtime_epingles_exact_head", "passed", relative.as_posix()))
    return payload


def _safe_branch(value: str) -> bool:
    return (
        bool(SAFE_BRANCH_RE.fullmatch(value))
        and ".." not in value
        and "//" not in value
        and not value.endswith(("/", ".lock"))
        and not value.startswith(("-", "/"))
    )


def _validate_repo_path(value: str, label: str, blockers: list[str]) -> None:
    if not value:
        blockers.append(f"{label} must not be empty")
        return
    path = PurePosixPath(value)
    if (
        path.is_absolute()
        or value == ".."
        or value.startswith("../")
        or "/../" in value
        or "://" in value
        or "\\" in value
        or re.match(r"^[A-Za-z]:", value)
    ):
        blockers.append(f"{label} must stay inside the repository")


def _extend_unique(target: list[str], values: list[str]) -> None:
    existing = set(target)
    for value in values:
        if value not in existing:
            target.append(value)
            existing.add(value)


def _validate_evidence_ref(value: str, label: str, blockers: list[str]) -> None:
    if not value:
        blockers.append(f"{label} must not be empty")
        return
    if any(character in value for character in "\r\n\t") or "\\" in value or re.match(r"^[A-Za-z]:", value):
        blockers.append(f"{label} must be a sanitized evidence reference")
        return
    scheme_match = re.match(r"^([A-Za-z][A-Za-z0-9+.-]*)://", value)
    if scheme_match:
        scheme = scheme_match.group(1).lower()
        if scheme not in SAFE_EVIDENCE_SCHEMES:
            blockers.append(f"{label} must use http, https, or openclaw-private scheme")
        elif scheme == "openclaw-private" and not is_private_ref(value):
            blockers.append(f"{label} must be a sanitized openclaw-private reference")
        return
    if value.lower().startswith("openclaw-private:"):
        blockers.append(f"{label} must be a sanitized openclaw-private reference")
        return
    _validate_repo_path(value, label, blockers)


def _finding_selected_for_reprise(finding: dict[str, Any]) -> bool:
    status = _text(finding.get("status")).lower()
    return finding.get("selected_for_reprise") is True or status in {
        "selected",
        "selected-for-fix",
        "fixed-pending-verify",
        "still-failing",
    }


def _load_epingles_artifact(args: Namespace, subcommand: str) -> dict[str, Any]:
    status = collect_status(args.repo, args.base, args.repo_slug)
    repo = Path(status["repo"])
    facts = dict(status["facts"])
    warnings = list(status["warnings"])
    blockers = list(status["blockers"])
    checks: list[dict[str, str]] = list(status["checks"])
    task = _text(getattr(args, "task", None))
    path = _artifact_file(repo, _text(getattr(args, "artifact_file", None)), task)
    display_path = _relative_or_absolute(path, repo)
    facts["epingles_file"] = display_path
    runtime_requested = subcommand == "verify" and _reprise_runtime_evidence_requested(args)
    repo_head_sha = _exact_repo_head(repo) if runtime_requested else ""

    artifact: dict[str, Any] | None = None
    if path is None:
        blockers.append(f"reprise {subcommand} needs --file or --task")
        checks.append(_check("reprise_epingles_file", "blocked", "missing"))
    elif runtime_requested:
        artifact = _load_committed_epingles_for_runtime(
            repo,
            path,
            repo_head_sha,
            blockers,
            checks,
        )
        if artifact is not None:
            checks.append(_check("reprise_epingles_file", "passed", display_path))
    elif not path.exists():
        blockers.append("missing Epingles artifact file")
        checks.append(_check("reprise_epingles_file", "blocked", display_path))
    else:
        raw, _, read_status = _read_epingles_snapshot(path)
        if raw is None or read_status != "ok":
            blockers.append(
                "cannot read bounded regular Epingles artifact without symlink components"
            )
            checks.append(_check("reprise_epingles_file", "blocked", read_status))
        else:
            try:
                payload = yaml.safe_load(raw.decode("utf-8"))
            except UnicodeDecodeError:
                blockers.append("Epingles artifact must be valid UTF-8")
                checks.append(_check("reprise_epingles_yaml", "blocked", "invalid UTF-8"))
            except yaml.YAMLError:
                blockers.append("invalid Epingles artifact YAML")
                checks.append(_check("reprise_epingles_yaml", "blocked", "invalid YAML"))
            else:
                if not isinstance(payload, dict):
                    blockers.append("Epingles artifact YAML must contain a mapping")
                    checks.append(_check("reprise_epingles_mapping", "blocked", "not mapping"))
                else:
                    artifact = payload
                    checks.append(_check("reprise_epingles_file", "passed", display_path))

    if artifact is not None:
        validation = validate_artifact(artifact, "epingles")
        warnings.extend(validation["warnings"])
        blockers.extend(validation["blockers"])
        checks.extend(validation["checks"])
        facts.update(validation["facts"])
        artifact_task = _text(artifact.get("task_id"))
        if task and artifact_task != task:
            blockers.append(f"Epingles artifact task_id does not match --task: {artifact_task or 'missing'}")
            checks.append(_check("reprise_epingles_task", "blocked", artifact_task or "missing"))
        elif not task:
            task = artifact_task
            checks.append(_check("reprise_epingles_task", "passed", task or "missing"))

    return {
        "repo": repo,
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
        "task": task,
        "path": path,
        "repo_head_sha": repo_head_sha,
        "artifact": artifact,
    }


def _selected_findings(
    artifact: dict[str, Any],
    selected_ids: list[str],
    blockers: list[str],
) -> list[dict[str, Any]]:
    findings = _items(artifact.get("findings"))
    by_id = {_text(finding.get("id")): finding for finding in findings if _text(finding.get("id"))}
    selected: list[dict[str, Any]] = []
    for finding_id in selected_ids:
        finding = by_id.get(finding_id)
        if finding is None:
            blockers.append(f"selected Epingles finding is missing: {finding_id}")
        else:
            selected.append(finding)
    if len(set(selected_ids)) != len(selected_ids):
        blockers.append("selected finding ids must be unique")
    return selected


def _build_plan(
    artifact: dict[str, Any],
    args: Namespace,
    blockers: list[str],
    checks: list[dict[str, str]],
) -> dict[str, Any]:
    selected_ids = _list(getattr(args, "selected_findings", []))
    if not selected_ids:
        blockers.append("reprise plan needs at least one --select-finding")
    selected = _selected_findings(artifact, selected_ids, blockers)

    target_branch = _text(getattr(args, "target_branch", None))
    target_head_sha = _text(getattr(args, "target_head_sha", None))
    if not target_branch or not _safe_branch(target_branch):
        blockers.append("reprise plan needs a safe --target-branch")
    if not HEX40_RE.fullmatch(target_head_sha):
        blockers.append("reprise plan needs --target-head-sha as a 40-character lowercase hex SHA")

    allowed_paths = _list(getattr(args, "allowed_paths", []))
    for finding in selected:
        _extend_unique(allowed_paths, _list(finding.get("affected_paths")))
    for index, path in enumerate(allowed_paths, start=1):
        _validate_repo_path(path, f"allowed_paths[{index}]", blockers)
    if not allowed_paths:
        blockers.append("reprise plan needs allowed paths from --allowed-path or selected findings")

    validations = _list(getattr(args, "validations", []))
    if not validations:
        blockers.append("reprise plan needs at least one --validation")

    stop_conditions = _list(getattr(args, "stop_conditions", []))
    if not stop_conditions:
        blockers.append("reprise plan needs at least one --stop-condition")

    boussole_profile = _text(getattr(args, "boussole_profile", None)) or "balanced"
    compagnon = _text(getattr(args, "compagnon", None)) or "codex-handoff"
    for label, value in (("boussole_profile", boussole_profile), ("compagnon", compagnon)):
        if not SAFE_ALIAS_RE.fullmatch(value) or "://" in value or "@" in value:
            blockers.append(f"reprise plan {label} must be a safe alias")

    selected_payload = [
        {
            "id": _text(finding.get("id")),
            "source_finding_id": _text(finding.get("source_finding_id")),
            "category": _text(finding.get("category")),
            "severity": _text(finding.get("severity")),
            "status": _text(finding.get("status")),
            "summary": _text(finding.get("summary")),
            "affected_paths": _list(finding.get("affected_paths")),
        }
        for finding in selected
    ]
    checks.append(_check("reprise_selected_findings", "passed" if selected else "blocked", str(len(selected))))

    fix_binding = canonical_role_bindings("tmux")["fix_model"]
    fix_binding_record = sanitize_binding(fix_binding)
    fix_binding_record["sha256"] = binding_sha256(fix_binding)
    return {
        "status": "blocked" if blockers else "ready",
        "source_epingles": {
            "id": _text(artifact.get("id")) or "missing",
            "task_id": _text(artifact.get("task_id")) or "missing",
        },
        "selected_findings": selected_payload,
        "target": {
            "base_branch": _text(getattr(args, "base", None)) or "dev",
            "branch": target_branch or None,
            "head_sha": target_head_sha or None,
        },
        "scope": {
            "allowed_paths": allowed_paths,
            "validation": validations,
            "stop_conditions": stop_conditions,
        },
        "policy": {
            "boussole_profile": boussole_profile,
            "compagnon": compagnon,
            "fix_role_binding": fix_binding_record,
            "live_model_catalog_evidence_required": True,
            "no_write": True,
            "apply_requires_future_explicit_command": True,
            "fresh_exact_head_review_required_after_fix": True,
            "auto_push": False,
            "auto_merge": False,
        },
    }


def _build_apply_guard(
    artifact: dict[str, Any],
    args: Namespace,
    blockers: list[str],
    checks: list[dict[str, str]],
) -> dict[str, Any]:
    selected_ids = _list(getattr(args, "selected_findings", []))
    if not selected_ids:
        blockers.append("reprise apply needs at least one --select-finding")
    selected = _selected_findings(artifact, selected_ids, blockers)
    for finding in selected:
        if not _finding_selected_for_reprise(finding):
            blockers.append(f"selected Epingles finding is not selected for Reprise: {_text(finding.get('id'))}")

    target_branch = _text(getattr(args, "target_branch", None))
    target_head_sha = _text(getattr(args, "target_head_sha", None))
    if not target_branch or not _safe_branch(target_branch):
        blockers.append("reprise apply needs a safe --target-branch")
    if not HEX40_RE.fullmatch(target_head_sha):
        blockers.append("reprise apply needs --target-head-sha as a 40-character lowercase hex SHA")

    allowed_paths = _list(getattr(args, "allowed_paths", []))
    for finding in selected:
        _extend_unique(allowed_paths, _list(finding.get("affected_paths")))
    for index, path in enumerate(allowed_paths, start=1):
        _validate_repo_path(path, f"allowed_paths[{index}]", blockers)
    if not allowed_paths:
        blockers.append("reprise apply needs allowed paths from --allowed-path or selected findings")

    validations = _list(getattr(args, "validations", []))
    if not validations:
        blockers.append("reprise apply needs at least one --validation")

    stop_conditions = _list(getattr(args, "stop_conditions", []))
    if not stop_conditions:
        blockers.append("reprise apply needs at least one --stop-condition")

    evidence_refs = _list(getattr(args, "evidence_refs", []))
    if not evidence_refs:
        blockers.append("reprise apply needs at least one --evidence-ref from a reviewed plan")
    for index, evidence_ref in enumerate(evidence_refs, start=1):
        _validate_evidence_ref(evidence_ref, f"evidence_refs[{index}]", blockers)

    approval = _text(getattr(args, "approval", None))
    if not approval:
        blockers.append("reprise apply needs explicit --approval text")
    elif any(character in approval for character in "\r\n\t"):
        blockers.append("reprise apply --approval must be one sanitized line")

    boussole_profile = _text(getattr(args, "boussole_profile", None)) or "balanced"
    compagnon = _text(getattr(args, "compagnon", None)) or "codex-handoff"
    for label, value in (("boussole_profile", boussole_profile), ("compagnon", compagnon)):
        if not SAFE_ALIAS_RE.fullmatch(value) or "://" in value or "@" in value:
            blockers.append(f"reprise apply {label} must be a safe alias")

    selected_payload = [
        {
            "id": _text(finding.get("id")),
            "source_finding_id": _text(finding.get("source_finding_id")),
            "category": _text(finding.get("category")),
            "severity": _text(finding.get("severity")),
            "current_status": _text(finding.get("status")),
            "summary": _text(finding.get("summary")),
            "affected_paths": _list(finding.get("affected_paths")),
        }
        for finding in selected
    ]
    checks.append(_check("reprise_apply_selected_findings", "passed" if selected else "blocked", str(len(selected))))
    checks.append(_check("reprise_apply_execution", "passed", "no write performed; live apply is not implemented"))

    fix_binding = canonical_role_bindings("tmux")["fix_model"]
    fix_binding_record = sanitize_binding(fix_binding)
    fix_binding_record["sha256"] = binding_sha256(fix_binding)
    return {
        "status": "blocked" if blockers else "ready",
        "source_epingles": {
            "id": _text(artifact.get("id")) or "missing",
            "task_id": _text(artifact.get("task_id")) or "missing",
        },
        "selected_findings": selected_payload,
        "target": {
            "base_branch": _text(getattr(args, "base", None)) or "dev",
            "branch": target_branch or None,
            "head_sha": target_head_sha or None,
        },
        "scope": {
            "allowed_paths": allowed_paths,
            "validation": validations,
            "stop_conditions": stop_conditions,
        },
        "evidence": {
            "plan_refs": evidence_refs,
        },
        "approval": {
            "text": approval or None,
            "explicit": bool(approval),
        },
        "policy": {
            "boussole_profile": boussole_profile,
            "compagnon": compagnon,
            "fix_role_binding": fix_binding_record,
            "live_model_catalog_evidence_required": True,
            "no_write": True,
            "live_apply_not_implemented": True,
            "future_live_apply_requires_confirm_apply": True,
            "fresh_exact_head_review_required_after_fix": True,
            "verification_required_after_fix": True,
            "auto_push": False,
            "auto_merge": False,
        },
    }


def collect_reprise_plan(args: Namespace) -> dict[str, Any]:
    loaded = _load_epingles_artifact(args, "plan")
    repo = loaded["repo"]
    facts = loaded["facts"]
    warnings = loaded["warnings"]
    blockers = loaded["blockers"]
    checks = loaded["checks"]
    artifact = loaded["artifact"]
    plan: dict[str, Any] | None = None

    if artifact is not None:
        plan = _build_plan(artifact, args, blockers, checks)
        facts["reprise_selected_findings"] = str(len(plan["selected_findings"]))
        facts["reprise_allowed_paths"] = str(len(plan["scope"]["allowed_paths"]))
        facts["reprise_validation_commands"] = str(len(plan["scope"]["validation"]))
        facts["reprise_stop_conditions"] = str(len(plan["scope"]["stop_conditions"]))

    return {
        "command": "reprise plan",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "task": loaded["task"] or None,
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks + [_check("no_write_boundary", "passed", "plan command emitted Reprise plan only")],
        "planned_actions": [
            "review reprise_plan before any future apply-capable command exists",
            "run fixes only through a later explicit Reprise apply command",
            "request fresh exact-head review after any future fix commit",
        ],
        "reprise_plan": plan,
    }


def collect_reprise_apply(args: Namespace) -> dict[str, Any]:
    loaded = _load_epingles_artifact(args, "apply")
    repo = loaded["repo"]
    facts = loaded["facts"]
    warnings = loaded["warnings"]
    blockers = loaded["blockers"]
    checks = loaded["checks"]
    artifact = loaded["artifact"]
    apply_guard: dict[str, Any] | None = None

    if artifact is not None:
        apply_guard = _build_apply_guard(artifact, args, blockers, checks)
        facts["reprise_apply_selected_findings"] = str(len(apply_guard["selected_findings"]))
        facts["reprise_apply_allowed_paths"] = str(len(apply_guard["scope"]["allowed_paths"]))
        facts["reprise_apply_validation_commands"] = str(len(apply_guard["scope"]["validation"]))
        facts["reprise_apply_stop_conditions"] = str(len(apply_guard["scope"]["stop_conditions"]))
        facts["reprise_apply_evidence_refs"] = str(len(apply_guard["evidence"]["plan_refs"]))
        facts["reprise_apply_approval"] = "present" if apply_guard["approval"]["explicit"] else "missing"

    return {
        "command": "reprise apply",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "task": loaded["task"] or None,
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks + [_check("no_write_boundary", "passed", "apply command emitted Reprise apply guard only")],
        "planned_actions": [
            "review reprise_apply before any future live apply implementation",
            "run any fix pass only through a later explicit --confirm-apply capable command",
            "verify fixes with reprise verify and request fresh exact-head review after any fix commit",
        ],
        "reprise_apply": apply_guard,
    }


def _build_verification(
    artifact: dict[str, Any],
    args: Namespace,
    blockers: list[str],
    checks: list[dict[str, str]],
) -> dict[str, Any]:
    selected_ids = _list(getattr(args, "selected_findings", []))
    if not selected_ids:
        blockers.append("reprise verify needs at least one --select-finding")
    selected = _selected_findings(artifact, selected_ids, blockers)
    for finding in selected:
        if not _finding_selected_for_reprise(finding):
            blockers.append(f"selected Epingles finding is not selected for Reprise: {_text(finding.get('id'))}")

    target_branch = _text(getattr(args, "target_branch", None))
    target_head_sha = _text(getattr(args, "target_head_sha", None))
    if not target_branch or not _safe_branch(target_branch):
        blockers.append("reprise verify needs a safe --target-branch")
    if not HEX40_RE.fullmatch(target_head_sha):
        blockers.append("reprise verify needs --target-head-sha as a 40-character lowercase hex SHA")

    validations = _list(getattr(args, "validations", []))
    if not validations:
        blockers.append("reprise verify needs at least one --validation")

    evidence_refs = _list(getattr(args, "evidence_refs", []))
    if not evidence_refs:
        blockers.append("reprise verify needs at least one --evidence-ref")
    for index, evidence_ref in enumerate(evidence_refs, start=1):
        _validate_evidence_ref(evidence_ref, f"evidence_refs[{index}]", blockers)

    outcome = _text(getattr(args, "outcome", None)).lower().replace("_", "-")
    if outcome not in VERIFY_OUTCOMES:
        blockers.append(
            "reprise verify needs --outcome fixed-pending-verify, resolved, accepted-risk, or still-failing"
        )

    selected_payload = [
        {
            "id": _text(finding.get("id")),
            "source_finding_id": _text(finding.get("source_finding_id")),
            "category": _text(finding.get("category")),
            "severity": _text(finding.get("severity")),
            "current_status": _text(finding.get("status")),
            "summary": _text(finding.get("summary")),
            "affected_paths": _list(finding.get("affected_paths")),
        }
        for finding in selected
    ]
    proposed_transitions = [
        {
            "finding_id": item["id"],
            "from": item["current_status"] or "unknown",
            "to": outcome or None,
            "evidence_refs": evidence_refs,
        }
        for item in selected_payload
    ]
    checks.append(_check("reprise_verify_selected_findings", "passed" if selected else "blocked", str(len(selected))))

    return {
        "status": "blocked" if blockers else "ready",
        "source_epingles": {
            "id": _text(artifact.get("id")) or "missing",
            "task_id": _text(artifact.get("task_id")) or "missing",
        },
        "selected_findings": selected_payload,
        "target": {
            "base_branch": _text(getattr(args, "base", None)) or "dev",
            "branch": target_branch or None,
            "head_sha": target_head_sha or None,
        },
        "evidence": {
            "validation": validations,
            "evidence_refs": evidence_refs,
        },
        "requested_outcome": outcome or None,
        "proposed_transitions": proposed_transitions,
        "policy": {
            "no_write": True,
            "artifact_update_requires_future_explicit_command": True,
            "fresh_exact_head_review_required_after_fix": outcome in {"resolved", "fixed-pending-verify"},
            "auto_push": False,
            "auto_merge": False,
        },
    }


def _exact_repo_head(repo: Path) -> str:
    git_context, _ = discover_git_context(repo)
    if git_context is None or git_context.root != repo.resolve():
        return ""
    result = run_git(
        git_context,
        "rev-parse",
        "--verify",
        "HEAD^{commit}",
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    return result.stdout.strip().lower() if result.returncode == 0 else ""


def _reprise_runtime_evidence_requested(args: Namespace) -> bool:
    optional_inputs = (
        "run_evidence",
        "expected_sha256",
        "private_ref",
        "compagnon",
        "compagnonnage_config_file",
        "fil_ariane_file",
        "fil_ariane_entry_id",
    )
    return any(getattr(args, name, None) is not None for name in optional_inputs) or bool(
        getattr(args, "confirm_fil_ariane", False)
    )


def _runtime_validation_sha256(
    verification: dict[str, Any],
    blockers: list[str],
    checks: list[dict[str, str]],
) -> str:
    evidence = verification.get("evidence")
    validations = evidence.get("validation") if isinstance(evidence, dict) else None
    if not isinstance(validations, list) or len(validations) != 1:
        blockers.append(
            "reprise verify runtime evidence needs exactly one --validation per cockpit run"
        )
        checks.append(_check("reprise_runtime_validation_binding", "blocked", "ambiguous"))
        return ""
    validation = validations[0]
    if not isinstance(validation, str):
        blockers.append("reprise verify runtime validation must be one command string")
        checks.append(_check("reprise_runtime_validation_binding", "blocked", "invalid"))
        return ""
    try:
        argv = shlex.split(validation)
    except ValueError:
        argv = []
    digest = command_argv_sha256(argv)
    if not digest:
        blockers.append("reprise verify runtime validation must parse to a non-empty argv")
        checks.append(_check("reprise_runtime_validation_binding", "blocked", "invalid"))
        return ""
    checks.append(_check("reprise_runtime_validation_binding", "passed", digest))
    return digest


def _runtime_status_allowed(outcome: str, terminal_status: str) -> bool:
    if outcome in {"resolved", "fixed-pending-verify"}:
        return terminal_status == "succeeded"
    if outcome == "still-failing":
        return terminal_status == "failed"
    if outcome == "accepted-risk":
        return terminal_status in {"succeeded", "failed"}
    return False


def _safe_runtime_evidence_refs(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    sanitized: list[str] = []
    for item in value:
        if not isinstance(item, str):
            continue
        candidate = item.strip()
        ref_blockers: list[str] = []
        _validate_evidence_ref(candidate, "runtime evidence reference", ref_blockers)
        if not ref_blockers:
            sanitized.append(candidate)
    return sanitized


def _sanitized_runtime_verification(
    value: object,
    *,
    rejected_evidence_refs: set[str] | None = None,
) -> dict[str, Any] | None:
    """Redact private argv and rejected values from runtime-facing reports."""

    if not isinstance(value, dict):
        return None
    evidence = value.get("evidence")
    validations = evidence.get("validation") if isinstance(evidence, dict) else None
    rejected = rejected_evidence_refs or set()
    evidence_refs = [
        reference
        for reference in _safe_runtime_evidence_refs(
            evidence.get("evidence_refs") if isinstance(evidence, dict) else None
        )
        if reference not in rejected
    ]
    target = value.get("target") if isinstance(value.get("target"), dict) else {}
    target_branch = _text(target.get("branch"))
    target_head_sha = _text(target.get("head_sha"))
    requested_outcome = _text(value.get("requested_outcome"))
    source = value.get("source_epingles") if isinstance(value.get("source_epingles"), dict) else {}
    source_id = _text(source.get("id"))
    source_task_id = _text(source.get("task_id"))

    selected_findings: list[dict[str, Any]] = []
    for finding in _items(value.get("selected_findings")):
        finding_id = _text(finding.get("id"))
        if not ID_RE.fullmatch(finding_id):
            continue
        selected_findings.append({"id": finding_id})

    transitions: list[dict[str, Any]] = []
    for transition in _items(value.get("proposed_transitions")):
        finding_id = _text(transition.get("finding_id"))
        transitions.append(
            {
                "finding_id": finding_id if ID_RE.fullmatch(finding_id) else None,
                "from": _safe_runtime_token(transition.get("from")),
                "to": requested_outcome if requested_outcome in VERIFY_OUTCOMES else None,
                "evidence_refs": evidence_refs,
            }
        )

    return {
        "status": value.get("status") if value.get("status") in {"ready", "blocked"} else "blocked",
        "source_epingles": {
            "id": source_id if ID_RE.fullmatch(source_id) else None,
            "task_id": source_task_id if ID_RE.fullmatch(source_task_id) else None,
        },
        "selected_findings": selected_findings,
        "target": {
            "base_branch": _text(target.get("base_branch")) or "dev",
            "branch": target_branch if _safe_branch(target_branch) else None,
            "head_sha": target_head_sha if HEX40_RE.fullmatch(target_head_sha) else None,
        },
        "evidence": {
            "validation_count": len(validations) if isinstance(validations, list) else 0,
            "evidence_refs": evidence_refs,
        },
        "requested_outcome": requested_outcome if requested_outcome in VERIFY_OUTCOMES else None,
        "proposed_transitions": transitions,
        "policy": value.get("policy") if isinstance(value.get("policy"), dict) else {},
    }


def _safe_runtime_alias(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    return (
        text
        if text
        and SAFE_ALIAS_RE.fullmatch(text)
        and not any(character in text for character in "/\\:@")
        else None
    )


def _safe_runtime_token(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,120}", text) else None


def _sanitized_compagnonnage_verification(value: object) -> dict[str, Any]:
    verification = value if isinstance(value, dict) else {}
    run_id_value = verification.get("run_id")
    run_id = (
        run_id_value.strip()
        if isinstance(run_id_value, str) and FIL_ARIANE_RUN_ID_RE.fullmatch(run_id_value.strip())
        else None
    )
    resume_value = verification.get("resume_from_run")
    resume_from_run = (
        resume_value.strip()
        if isinstance(resume_value, str) and FIL_ARIANE_RUN_ID_RE.fullmatch(resume_value.strip())
        else None
    )
    digest_value = verification.get("sha256")
    digest = (
        digest_value.strip()
        if isinstance(digest_value, str) and HEX64_RE.fullmatch(digest_value.strip())
        else None
    )
    status_value = verification.get("terminal_status")
    terminal_status = (
        status_value.strip()
        if isinstance(status_value, str) and status_value.strip() in SAFE_RUNTIME_STATUSES
        else None
    )
    attempt_value = verification.get("attempt")
    attempt = (
        attempt_value
        if isinstance(attempt_value, int) and not isinstance(attempt_value, bool) and attempt_value > 0
        else None
    )
    resumable_value = verification.get("resumable")
    resumable = resumable_value if isinstance(resumable_value, bool) else None
    permission_value = verification.get("permission_tier")
    permission_tier = (
        permission_value.strip()
        if isinstance(permission_value, str) and permission_value.strip() in SAFE_PERMISSION_TIERS
        else None
    )
    policy_value = verification.get("evidence_policy")
    policy = policy_value if isinstance(policy_value, dict) else {}

    return {
        "verified": verification.get("verified") is True,
        "source_kind": (
            "speculoos.cockpit-run"
            if verification.get("source_kind") == "speculoos.cockpit-run"
            else None
        ),
        "source_schema_version": "0.2" if verification.get("source_schema_version") == "0.2" else None,
        "sha256": digest,
        "command_sha256": (
            verification.get("command_sha256")
            if isinstance(verification.get("command_sha256"), str)
            and HEX64_RE.fullmatch(verification["command_sha256"])
            else None
        ),
        "run_id": run_id,
        "attempt": attempt,
        "terminal_status": terminal_status,
        "resumable": resumable,
        "resume_from_run": resume_from_run,
        "executor": _safe_runtime_alias(verification.get("executor")),
        "compagnon": _safe_runtime_alias(verification.get("compagnon")),
        "mode": "validation" if verification.get("mode") == "validation" else None,
        "permission_tier": permission_tier,
        "evidence_policy": {
            "required": policy.get("required") is True,
            "structured_report": _safe_runtime_token(policy.get("structured_report")),
            "changed_files": _safe_runtime_token(policy.get("changed_files")),
        },
        "worker_authority": {
            "merge": False,
            "publish": False,
            "output_role": "evidence",
        },
        "execution": {"runs_executor": False, "writes": False},
        "private_boundary": "argv, changed files, output, evidence path, and host details omitted",
    }


def _sanitized_compagnonnage_blockers(values: object) -> list[str]:
    if not isinstance(values, list):
        return ["Compagnonnage runtime evidence validation failed"]
    sanitized: list[str] = []
    for value in values:
        text = value if isinstance(value, str) else ""
        sanitized.append(
            text
            if text in SAFE_COMPAGNONNAGE_BLOCKERS
            else "Compagnonnage runtime evidence validation failed"
        )
    deduplicated: list[str] = []
    _extend_unique(deduplicated, sanitized)
    return deduplicated


def _sanitized_runtime_facts(value: object) -> dict[str, str]:
    """Expose only bounded, non-host-specific runtime verification facts."""

    facts = value if isinstance(value, dict) else {}
    safe: dict[str, str] = {}
    branch_keys = {"base_branch", "branch"}
    enum_values = {
        "worktree": {"clean", "dirty", "unknown"},
        "base_branch_present": {"true", "false"},
        "reprise_runtime_evidence": {"requested", "not_requested"},
        "reprise_fil_ariane_applied": {"true", "false"},
    }
    count_keys = {
        "ahead",
        "behind",
        "reprise_verify_selected_findings",
        "reprise_verify_validation_commands",
        "reprise_verify_evidence_refs",
    }
    for key in branch_keys:
        text = _text(facts.get(key))
        if _safe_branch(text):
            safe[key] = text
    head = _text(facts.get("head"))
    if re.fullmatch(r"[0-9a-f]{7,40}", head):
        safe["head"] = head
    for key, allowed in enum_values.items():
        text = _text(facts.get(key))
        if text in allowed:
            safe[key] = text
    for key in count_keys:
        text = _text(facts.get(key))
        if text.isdigit():
            safe[key] = text
    artifact_file = _text(facts.get("epingles_file"))
    artifact_file_blockers: list[str] = []
    if artifact_file in {"external", "missing", "unsafe"}:
        safe["epingles_file"] = artifact_file
    elif artifact_file:
        _validate_repo_path(artifact_file, "epingles_file", artifact_file_blockers)
        if not artifact_file_blockers:
            safe["epingles_file"] = artifact_file
    outcome = _text(facts.get("reprise_verify_outcome"))
    if outcome in VERIFY_OUTCOMES:
        safe["reprise_verify_outcome"] = outcome
    compagnon = _safe_runtime_alias(facts.get("reprise_runtime_compagnon"))
    if compagnon:
        safe["reprise_runtime_compagnon"] = compagnon
    return safe


def _sanitized_runtime_messages(value: object, *, warning: bool = False) -> list[str]:
    if not isinstance(value, list):
        return []
    sanitized: list[str] = []
    safe_uri_contract_messages = {
        "reprise verify runtime private reference must use a sanitized openclaw-private:// alias",
        "reprise verify runtime evidence needs exactly one sanitized openclaw-private:// reference",
    }
    for item in value:
        text = item.strip() if isinstance(item, str) else ""
        if not text:
            continue
        if ": " in text:
            text = text.split(": ", 1)[0]
        if text not in safe_uri_contract_messages and (
            any(character in text for character in "\r\n\t\\")
            or "/" in text
            or "openclaw-private" in text.lower()
            or "http:" in text.lower()
            or "https:" in text.lower()
            or len(text) > 240
        ):
            text = (
                "Reprise runtime verification emitted warnings"
                if warning
                else "Reprise runtime verification blocked"
            )
        if text not in sanitized:
            sanitized.append(text)
    return sanitized


def _sanitized_runtime_checks(value: object) -> list[dict[str, str]]:
    if not isinstance(value, list):
        return []
    sanitized: list[dict[str, str]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        name = _text(item.get("name"))
        status = _text(item.get("status"))
        if not re.fullmatch(r"[a-z0-9_]+", name) or status not in {
            "passed",
            "blocked",
            "warning",
        }:
            continue
        sanitized.append(
            {
                "name": name,
                "status": status,
                "detail": "redacted" if _text(item.get("detail")) else "",
            }
        )
    return sanitized


def _collect_reprise_runtime_evidence(
    args: Namespace,
    repo: Path,
    task: str,
    verification: dict[str, Any],
    repo_head_sha: str,
    blockers: list[str],
    warnings: list[str],
    checks: list[dict[str, str]],
) -> dict[str, Any]:
    run_evidence = _text(getattr(args, "run_evidence", None))
    expected_sha256 = _text(getattr(args, "expected_sha256", None))
    private_ref = _text(getattr(args, "private_ref", None))
    if not run_evidence:
        blockers.append("reprise verify runtime evidence needs --run-evidence")
    if not expected_sha256:
        blockers.append("reprise verify runtime evidence needs --expected-sha256")
    private_ref_is_valid = bool(private_ref and is_private_ref(private_ref))
    if not private_ref:
        blockers.append("reprise verify runtime evidence needs --private-ref")
        checks.append(_check("reprise_runtime_private_ref", "blocked", "missing"))
    elif not private_ref_is_valid:
        blockers.append(
            "reprise verify runtime private reference must use a sanitized openclaw-private:// alias"
        )
        checks.append(_check("reprise_runtime_private_ref", "blocked", "invalid"))
    else:
        checks.append(_check("reprise_runtime_private_ref", "passed", "opaque alias"))
    target = verification.get("target")
    target_head_sha = _text(target.get("head_sha")) if isinstance(target, dict) else ""
    if not HEX40_RE.fullmatch(repo_head_sha):
        blockers.append("reprise verify runtime evidence could not capture exact repository HEAD")
        checks.append(_check("reprise_runtime_repo_head", "blocked", "missing"))
    elif target_head_sha != repo_head_sha:
        blockers.append("reprise verify runtime evidence target head does not match current repository HEAD")
        checks.append(_check("reprise_runtime_repo_head", "blocked", repo_head_sha))
    else:
        checks.append(_check("reprise_runtime_repo_head", "passed", repo_head_sha))

    evidence = verification.get("evidence")
    evidence_refs = evidence.get("evidence_refs") if isinstance(evidence, dict) else None
    private_evidence_refs = (
        [
            item.strip()
            for item in evidence_refs
            if isinstance(item, str) and is_private_ref(item.strip())
        ]
        if isinstance(evidence_refs, list)
        else []
    )
    if private_ref_is_valid and (
        len(private_evidence_refs) != 1 or private_evidence_refs[0] != private_ref
    ):
        blockers.append(
            "reprise verify runtime private reference must match exactly one declared private --evidence-ref"
        )
        checks.append(_check("reprise_runtime_evidence_ref_binding", "blocked", "ambiguous"))
    elif private_ref_is_valid:
        checks.append(_check("reprise_runtime_evidence_ref_binding", "passed", "exact single match"))
    validation_sha256 = _runtime_validation_sha256(verification, blockers, checks)

    runtime_report: dict[str, Any] = {
        "requested": True,
        "status": "blocked",
        "compagnonnage": None,
        "fil_ariane": None,
    }
    if blockers:
        checks.append(_check("reprise_runtime_prerequisites", "blocked", "Reprise verification is not ready"))
        return runtime_report

    compagnonnage_args = Namespace(
        repo=getattr(args, "repo", "."),
        base=getattr(args, "base", "dev"),
        repo_slug=getattr(args, "repo_slug", None),
        config_file=getattr(args, "compagnonnage_config_file", None),
        task=task,
        mode="validation",
        run_evidence=run_evidence,
        expected_sha256=expected_sha256,
        expected_command_sha256=validation_sha256,
        compagnon=getattr(args, "compagnon", None),
    )
    compagnonnage_report = collect_compagnonnage_verify_run(compagnonnage_args)
    if compagnonnage_report["warnings"]:
        _extend_unique(warnings, ["Compagnonnage emitted validation warnings"])
    compagnonnage_blockers = _sanitized_compagnonnage_blockers(compagnonnage_report["blockers"])
    _extend_unique(blockers, compagnonnage_blockers)
    checks.append(
        _check(
            "reprise_runtime_compagnonnage",
            "blocked" if compagnonnage_blockers else "passed",
            "bounded validation evidence rejected" if compagnonnage_blockers else "bounded validation evidence accepted",
        )
    )
    sanitized_compagnonnage = _sanitized_compagnonnage_verification(
        compagnonnage_report["verification"]
    )
    runtime_report["compagnonnage"] = sanitized_compagnonnage
    terminal_status = _text(sanitized_compagnonnage.get("terminal_status"))
    requested_outcome = _text(verification.get("requested_outcome"))
    if not blockers and not _runtime_status_allowed(requested_outcome, terminal_status):
        blockers.append(
            "reprise verify cockpit-run terminal status conflicts with requested outcome"
        )
        checks.append(_check("reprise_runtime_terminal_status", "blocked", terminal_status or "missing"))
    elif not blockers:
        checks.append(_check("reprise_runtime_terminal_status", "passed", terminal_status))
    if blockers:
        return runtime_report

    finding_ids: list[str] = []
    selected_findings = verification.get("selected_findings")
    if isinstance(selected_findings, list):
        finding_ids = [
            _text(finding.get("id"))
            for finding in selected_findings
            if isinstance(finding, dict)
        ]
    if bool(getattr(args, "confirm_fil_ariane", False)) and _exact_repo_head(repo) != repo_head_sha:
        blockers.append("reprise verify runtime evidence repository HEAD changed before Fil d'Ariane write")
        checks.append(_check("reprise_runtime_repo_head_stable", "blocked", "HEAD changed"))
        return runtime_report
    if bool(getattr(args, "confirm_fil_ariane", False)):
        checks.append(_check("reprise_runtime_repo_head_stable", "passed", repo_head_sha))

    fil_ariane_args = Namespace(
        repo=getattr(args, "repo", "."),
        base=getattr(args, "base", "dev"),
        repo_slug=getattr(args, "repo_slug", None),
        task=task,
        run_evidence=run_evidence,
        private_ref=private_ref,
        expected_sha256=expected_sha256,
        entry_id=getattr(args, "fil_ariane_entry_id", None),
        artifact_file=getattr(args, "fil_ariane_file", None),
        confirm_record=bool(getattr(args, "confirm_fil_ariane", False)),
        expected_repo_head_sha=repo_head_sha,
    )
    transition_context = {
        "workflow_transition": "reprise-verify",
        "finding_ids": finding_ids,
        "requested_outcome": _text(verification.get("requested_outcome")),
        "target_head_sha": _text(verification.get("target", {}).get("head_sha")),
        "compagnon": _text(sanitized_compagnonnage.get("compagnon")),
        "mode": "validation",
        "validation_sha256": validation_sha256,
        "evidence_ref": private_ref,
    }
    fil_ariane_report = collect_record_run(
        fil_ariane_args,
        transition_context=transition_context,
    )
    _extend_unique(warnings, list(fil_ariane_report["warnings"]))
    _extend_unique(blockers, list(fil_ariane_report["blockers"]))
    checks.extend(
        check
        for check in fil_ariane_report["checks"]
        if check.get("name") not in {"write_boundary", "no_write_boundary"}
    )
    runtime_report["fil_ariane"] = {
        "status": fil_ariane_report["status"],
        "artifact_file": fil_ariane_report["facts"].get("artifact_file"),
        "proposed_entry": fil_ariane_report["proposed_entry"],
        "applied": fil_ariane_report["applied"],
        "write_state": fil_ariane_report.get("write_state"),
        "temporary_residue": fil_ariane_report["facts"].get("temporary_residue"),
    }
    runtime_report["status"] = (
        "blocked" if blockers else "recorded" if fil_ariane_report["applied"] else "planned"
    )
    return runtime_report


def collect_reprise_verify(args: Namespace) -> dict[str, Any]:
    loaded = _load_epingles_artifact(args, "verify")
    repo = loaded["repo"]
    facts = loaded["facts"]
    warnings = loaded["warnings"]
    blockers = loaded["blockers"]
    checks = loaded["checks"]
    artifact = loaded["artifact"]
    verification: dict[str, Any] | None = None
    runtime_evidence: dict[str, Any] | None = None
    runtime_requested = _reprise_runtime_evidence_requested(args)
    repo_head_sha = loaded["repo_head_sha"] if runtime_requested else ""

    if artifact is not None:
        verification = _build_verification(artifact, args, blockers, checks)
        if runtime_requested:
            runtime_evidence = _collect_reprise_runtime_evidence(
                args,
                repo,
                loaded["task"],
                verification,
                repo_head_sha,
                blockers,
                warnings,
                checks,
            )
        facts["reprise_verify_selected_findings"] = str(len(verification["selected_findings"]))
        facts["reprise_verify_validation_commands"] = str(len(verification["evidence"]["validation"]))
        facts["reprise_verify_evidence_refs"] = str(len(verification["evidence"]["evidence_refs"]))
        facts["reprise_verify_outcome"] = str(verification["requested_outcome"] or "")
        facts["reprise_runtime_evidence"] = "requested" if runtime_evidence is not None else "not_requested"
        if runtime_evidence is not None:
            compagnon = runtime_evidence.get("compagnonnage")
            fil_ariane = runtime_evidence.get("fil_ariane")
            facts["reprise_runtime_compagnon"] = (
                _text(compagnon.get("compagnon")) if isinstance(compagnon, dict) else "unresolved"
            ) or "unresolved"
            facts["reprise_fil_ariane_applied"] = (
                "true" if isinstance(fil_ariane, dict) and fil_ariane.get("applied") is True else "false"
            )

    fil_ariane = (
        runtime_evidence.get("fil_ariane")
        if runtime_evidence and isinstance(runtime_evidence.get("fil_ariane"), dict)
        else None
    )
    fil_ariane_applied = bool(
        fil_ariane and fil_ariane.get("applied") is True
    )
    fil_ariane_write_state = _text(fil_ariane.get("write_state")) if fil_ariane else ""
    temporary_residue = (
        _text(fil_ariane.get("temporary_residue")) if fil_ariane else ""
    )
    boundary_check = (
        _check(
            "write_boundary",
            "passed",
            "explicit confirmation wrote only the sanitized Fil d'Ariane artifact",
        )
        if fil_ariane_applied
        else _check(
            "write_boundary",
            "blocked",
            (
                "final artifact was not confirmed; invocation temporary "
                f"residue is {temporary_residue} and requires inspection"
            ),
        )
        if temporary_residue in {"preserved", "unknown"}
        else _check(
            "write_boundary",
            "blocked",
            "artifact write outcome is indeterminate; inspect before retry",
        )
        if fil_ariane_write_state == "indeterminate"
        else _check("no_write_boundary", "passed", "no artifact write performed")
    )

    runtime_private_ref = _text(getattr(args, "private_ref", None))
    rejected_runtime_refs = (
        {runtime_private_ref}
        if runtime_requested
        and runtime_private_ref
        and not is_private_ref(runtime_private_ref)
        else set()
    )
    public_verification = (
        _sanitized_runtime_verification(
            verification,
            rejected_evidence_refs=rejected_runtime_refs,
        )
        if runtime_requested
        else verification
    )
    public_facts = _sanitized_runtime_facts(facts) if runtime_requested else facts
    public_warnings = (
        _sanitized_runtime_messages(warnings, warning=True)
        if runtime_requested
        else warnings
    )
    public_blockers = (
        _sanitized_runtime_messages(blockers)
        if runtime_requested
        else blockers
    )
    public_checks = (
        _sanitized_runtime_checks(checks + [boundary_check])
        if runtime_requested
        else checks + [boundary_check]
    )
    repo_slug = _text(getattr(args, "repo_slug", None))
    public_repo_slug = (
        repo_slug
        if not runtime_requested
        or re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo_slug)
        else None
    )
    public_task = loaded["task"] or None
    if runtime_requested and (not isinstance(public_task, str) or not ID_RE.fullmatch(public_task)):
        public_task = None

    return {
        "command": "reprise verify",
        "repo": "." if runtime_requested else str(repo),
        "repo_slug": public_repo_slug,
        "task": public_task,
        "status": "blocked" if blockers else "recorded" if fil_ariane_applied else "ok",
        "facts": public_facts,
        "warnings": public_warnings,
        "blockers": public_blockers,
        "checks": public_checks,
        "planned_actions": [
            "review reprise_verification and any runtime evidence before updating Epingles",
            "write Epingles state transitions only through a later explicit apply-capable command",
            "request fresh exact-head review after any future fix commit",
        ],
        "reprise_verification": public_verification,
        "runtime_evidence": runtime_evidence,
    }


def _request_review_command_args(
    *,
    args: Namespace,
    pr_number: str,
    reviewer: str,
    target_branch: str,
    target_head_sha: str,
    confirm: bool,
) -> list[str]:
    command_args = [
        "--repo",
        _text(getattr(args, "repo", None)) or ".",
        "--base",
        _text(getattr(args, "base", None)) or "dev",
        "--reviewer",
        reviewer,
        "--pr",
        pr_number,
        "--expected-base",
        _text(getattr(args, "base", None)) or "dev",
        "--expected-head-branch",
        target_branch,
        "--expected-head-sha",
        target_head_sha,
        "--broker-command",
        "mergeguez",
        "--broker-with-project-token",
    ]
    repo_slug = _text(getattr(args, "repo_slug", None))
    if repo_slug:
        command_args.extend(["--repo-slug", repo_slug])
    if confirm:
        command_args.append("--confirm-request")
    else:
        command_args.append("--dry-run")
    command_args.append("--json")
    return command_args


def _build_review_request(
    artifact: dict[str, Any],
    args: Namespace,
    blockers: list[str],
    checks: list[dict[str, str]],
) -> dict[str, Any]:
    selected_ids = _list(getattr(args, "selected_findings", []))
    if not selected_ids:
        blockers.append("reprise request-review needs at least one --select-finding")
    selected = _selected_findings(artifact, selected_ids, blockers)
    for finding in selected:
        if not _finding_selected_for_reprise(finding):
            blockers.append(f"selected Epingles finding is not selected for Reprise: {_text(finding.get('id'))}")

    pr_number = _text(getattr(args, "pr", None)).removeprefix("#")
    if not pr_number or not pr_number.isdigit() or int(pr_number) < 1:
        blockers.append("reprise request-review needs a positive --pr number")

    target_branch = _text(getattr(args, "target_branch", None))
    target_head_sha = _text(getattr(args, "target_head_sha", None))
    if not target_branch or not _safe_branch(target_branch):
        blockers.append("reprise request-review needs a safe --target-branch")
    if not HEX40_RE.fullmatch(target_head_sha):
        blockers.append("reprise request-review needs --target-head-sha as a 40-character lowercase hex SHA")

    reviewer = _text(getattr(args, "reviewer", None)) or "mergeguez"
    if reviewer not in SUPPORTED_REVIEWERS:
        blockers.append("reprise request-review supports only --reviewer mergeguez")

    validations = _list(getattr(args, "validations", []))
    if not validations:
        blockers.append("reprise request-review needs at least one --validation")

    evidence_refs = _list(getattr(args, "evidence_refs", []))
    if not evidence_refs:
        blockers.append("reprise request-review needs at least one --evidence-ref")
    for index, evidence_ref in enumerate(evidence_refs, start=1):
        _validate_evidence_ref(evidence_ref, f"evidence_refs[{index}]", blockers)

    selected_payload = [
        {
            "id": _text(finding.get("id")),
            "source_finding_id": _text(finding.get("source_finding_id")),
            "category": _text(finding.get("category")),
            "severity": _text(finding.get("severity")),
            "current_status": _text(finding.get("status")),
            "summary": _text(finding.get("summary")),
            "affected_paths": _list(finding.get("affected_paths")),
        }
        for finding in selected
    ]
    checks.append(
        _check("reprise_request_review_selected_findings", "passed" if selected else "blocked", str(len(selected)))
    )
    checks.append(
        _check(
            "review_request_execution",
            "passed",
            "no write performed; use top-level request-review with --confirm-request",
        )
    )

    dry_run_args = _request_review_command_args(
        args=args,
        pr_number=pr_number,
        reviewer=reviewer,
        target_branch=target_branch,
        target_head_sha=target_head_sha,
        confirm=False,
    )
    live_args = _request_review_command_args(
        args=args,
        pr_number=pr_number,
        reviewer=reviewer,
        target_branch=target_branch,
        target_head_sha=target_head_sha,
        confirm=True,
    )

    return {
        "status": "blocked" if blockers else "ready",
        "source_epingles": {
            "id": _text(artifact.get("id")) or "missing",
            "task_id": _text(artifact.get("task_id")) or "missing",
        },
        "selected_findings": selected_payload,
        "target": {
            "base_branch": _text(getattr(args, "base", None)) or "dev",
            "pull_request": int(pr_number) if pr_number.isdigit() else None,
            "branch": target_branch or None,
            "head_sha": target_head_sha or None,
        },
        "evidence": {
            "validation": validations,
            "evidence_refs": evidence_refs,
        },
        "reviewer": reviewer,
        "command_shape": {
            "command": "speculoos request-review",
            "dry_run_args": dry_run_args,
            "live_request_args": live_args,
        },
        "policy": {
            "no_write": True,
            "live_request_requires_top_level_request_review_confirm": True,
            "fresh_exact_head_review_required_after_fix": True,
            "auto_push": False,
            "auto_merge": False,
        },
    }


def collect_reprise_request_review(args: Namespace) -> dict[str, Any]:
    loaded = _load_epingles_artifact(args, "request-review")
    repo = loaded["repo"]
    facts = loaded["facts"]
    warnings = loaded["warnings"]
    blockers = loaded["blockers"]
    checks = loaded["checks"]
    artifact = loaded["artifact"]
    review_request: dict[str, Any] | None = None

    if artifact is not None:
        review_request = _build_review_request(artifact, args, blockers, checks)
        facts["reprise_request_review_selected_findings"] = str(len(review_request["selected_findings"]))
        facts["reprise_request_review_validation_commands"] = str(len(review_request["evidence"]["validation"]))
        facts["reprise_request_review_evidence_refs"] = str(len(review_request["evidence"]["evidence_refs"]))
        facts["reprise_request_review_pr"] = str(review_request["target"]["pull_request"] or "")
        facts["reprise_request_review_reviewer"] = str(review_request["reviewer"] or "")

    return {
        "command": "reprise request-review",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "task": loaded["task"] or None,
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks
        + [_check("no_write_boundary", "passed", "request-review command emitted Reprise review request plan only")],
        "planned_actions": [
            "review reprise_review_request before any live review request",
            "run the emitted top-level request-review dry-run before --confirm-request",
            "request fresh exact-head Mergeguez review only through top-level request-review --confirm-request",
        ],
        "reprise_review_request": review_request,
    }


def reprise_command(args: Namespace) -> int:
    command = getattr(args, "reprise_command", None)
    if command == "plan":
        report = collect_reprise_plan(args)
    elif command == "apply":
        report = collect_reprise_apply(args)
    elif command == "verify":
        report = collect_reprise_verify(args)
    elif command == "request-review":
        report = collect_reprise_request_review(args)
    else:
        report = {
            "command": "reprise",
            "status": "blocked",
            "facts": {},
            "warnings": [],
            "blockers": ["reprise needs a subcommand such as plan, apply, verify, or request-review"],
            "checks": [],
        }
    emit_report(report, getattr(args, "json", False))
    return 1 if report["blockers"] else 0
