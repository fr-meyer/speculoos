"""Bounded Moulinette automation-loop planning and local run-state commands."""

from __future__ import annotations

import os
import shlex
import stat
import subprocess
from datetime import datetime, timezone
import re
from argparse import Namespace
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from .artifacts import SUPPORTED_KINDS, validate_artifact
from .reporting import emit_report
from .runtime_gate import collect_runtime_gate_check
from .status import collect_status

HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
SAFE_ALIAS_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/+-]*$")
SAFE_BRANCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]*$")
SAFE_RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$")
SOURCE_ARTIFACT_KINDS = {"fresque", "croquis", "feuilleton", "loupe"}
SHELL_POLICIES = {"argv_only_no_shell", "no_shell", "manual_only"}
RUN_STATE_DIR = Path(".speculoos/moulinettes/runs")


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _list(values: object) -> list[str]:
    if not isinstance(values, list):
        return []
    return [str(value).strip() for value in values if str(value).strip()]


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


def _safe_alias(value: str) -> bool:
    return bool(SAFE_ALIAS_RE.fullmatch(value)) and "://" not in value and "@" not in value


def _positive_int(value: object) -> int | None:
    try:
        parsed = int(str(value))
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _artifact_path(repo: Path, raw: str) -> Path:
    path = Path(raw)
    return path if path.is_absolute() else repo / path


def _display_path(repo: Path, path: Path) -> str:
    try:
        return str(path.relative_to(repo))
    except ValueError:
        return str(path)


def _utc_timestamp() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _safe_run_id(value: str) -> bool:
    return bool(SAFE_RUN_ID_RE.fullmatch(value))


def _state_path(repo: Path, run_id: str) -> Path:
    return repo / RUN_STATE_DIR / f"{run_id}.yaml"


def _load_yaml_mapping(path: Path, label: str, blockers: list[str]) -> dict[str, Any] | None:
    if not path.exists():
        blockers.append(f"missing {label}: {path}")
        return None
    try:
        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as exc:
        blockers.append(f"cannot read {label}: {exc}")
        return None
    except yaml.YAMLError as exc:
        blockers.append(f"invalid {label} YAML: {exc}")
        return None
    if not isinstance(loaded, dict):
        blockers.append(f"{label} must contain a mapping")
        return None
    return loaded


def _path_is_regular_without_symlinks(path: Path) -> bool:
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


def _read_moulinette_artifact_snapshot(
    path: Path,
) -> tuple[bytes | None, os.stat_result | None, str]:
    """Read one regular, non-symlink artifact through a verified descriptor."""

    absolute = Path(os.path.abspath(path))
    if not _path_is_regular_without_symlinks(absolute):
        return None, None, "not regular or symlinked"
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    try:
        file_descriptor = os.open(absolute, flags)
    except OSError:
        return None, None, "unreadable"
    try:
        opened_metadata = os.fstat(file_descriptor)
        if not stat.S_ISREG(opened_metadata.st_mode):
            return None, None, "not regular or symlinked"
        try:
            current_metadata = os.lstat(absolute)
        except OSError:
            return None, None, "unreadable"
        if (
            not _path_is_regular_without_symlinks(absolute)
            or not os.path.samestat(opened_metadata, current_metadata)
        ):
            return None, None, "not regular or symlinked"
        chunks: list[bytes] = []
        while True:
            chunk = os.read(file_descriptor, 65_536)
            if not chunk:
                break
            chunks.append(chunk)
        return b"".join(chunks), opened_metadata, "ok"
    except OSError:
        return None, None, "unreadable"
    finally:
        os.close(file_descriptor)


def _load_committed_moulinette_artifact(
    repo: Path,
    path: Path,
    blockers: list[str],
    checks: list[dict[str, str]],
) -> dict[str, Any] | None:
    relative = _repo_relative_path(repo, path)
    if relative is None or not _path_is_regular_without_symlinks(path):
        blockers.append(
            "moulinette run requires a regular artifact file inside the repository with no symlink components"
        )
        detail = "outside repository" if relative is None else "not regular or symlinked"
        checks.append(_check("moulinette_artifact_exact_head", "blocked", detail))
        return None

    head = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--verify", "HEAD^{commit}"],
        check=False,
        capture_output=True,
        text=True,
    )
    head_sha = head.stdout.strip() if head.returncode == 0 else ""
    if not HEX40_RE.fullmatch(head_sha):
        blockers.append("moulinette run could not capture exact repository HEAD")
        checks.append(_check("moulinette_artifact_exact_head", "blocked", "HEAD unavailable"))
        return None

    tree_entry = subprocess.run(
        ["git", "-C", str(repo), "ls-tree", "-z", head_sha, "--", relative.as_posix()],
        check=False,
        capture_output=True,
    )
    entry = tree_entry.stdout.rstrip(b"\0") if tree_entry.returncode == 0 else b""
    metadata = entry.split(b"\t", 1)[0].split() if entry else []
    if len(metadata) != 3 or metadata[0] not in {b"100644", b"100755"} or metadata[1] != b"blob":
        blockers.append(
            "moulinette run requires an artifact committed as a regular file "
            "at exact repository HEAD"
        )
        checks.append(_check("moulinette_artifact_exact_head", "blocked", "not a regular HEAD blob"))
        return None

    committed = subprocess.run(
        ["git", "-C", str(repo), "cat-file", "blob", metadata[2].decode("ascii")],
        check=False,
        capture_output=True,
    )
    if committed.returncode != 0:
        blockers.append("moulinette run could not read the artifact blob from exact repository HEAD")
        checks.append(_check("moulinette_artifact_exact_head", "blocked", "HEAD blob unavailable"))
        return None
    current, worktree_metadata, read_status = _read_moulinette_artifact_snapshot(path)
    if read_status == "not regular or symlinked":
        blockers.append(
            "moulinette run requires a regular artifact file inside the repository with no symlink components"
        )
        checks.append(_check("moulinette_artifact_exact_head", "blocked", read_status))
        return None
    if read_status != "ok" or current is None or worktree_metadata is None:
        blockers.append("moulinette run could not read the artifact worktree file")
        checks.append(_check("moulinette_artifact_exact_head", "blocked", "worktree file unreadable"))
        return None

    expected_executable = metadata[0] == b"100755"
    worktree_executable = bool(worktree_metadata.st_mode & stat.S_IXUSR)
    if worktree_executable != expected_executable:
        blockers.append("moulinette run requires artifact executable mode matching exact repository HEAD")
        checks.append(_check("moulinette_artifact_exact_head", "blocked", "worktree mode differs"))
        return None
    if current != committed.stdout:
        blockers.append("moulinette run requires artifact bytes matching the tracked blob at exact repository HEAD")
        checks.append(_check("moulinette_artifact_exact_head", "blocked", "worktree bytes differ"))
        return None

    try:
        loaded = yaml.safe_load(committed.stdout.decode("utf-8"))
    except UnicodeDecodeError:
        blockers.append("moulinette artifact must be UTF-8 YAML")
        checks.append(_check("moulinette_artifact_exact_head", "blocked", "invalid UTF-8"))
        return None
    except yaml.YAMLError:
        blockers.append("invalid moulinette artifact YAML")
        checks.append(_check("moulinette_artifact_exact_head", "blocked", "invalid YAML"))
        return None
    if not isinstance(loaded, dict):
        blockers.append("moulinette artifact must contain a mapping")
        checks.append(_check("moulinette_artifact_exact_head", "blocked", "not mapping"))
        return None
    checks.append(_check("moulinette_artifact_exact_head", "passed", relative.as_posix()))
    return loaded


def _write_state(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")


def _parse_source_artifact(value: str, index: int, blockers: list[str]) -> tuple[str, str]:
    if ":" not in value:
        blockers.append(f"source_artifacts[{index}] must use kind:path")
        return "", ""
    kind, raw_path = value.split(":", 1)
    kind = kind.strip()
    raw_path = raw_path.strip()
    if kind not in SOURCE_ARTIFACT_KINDS:
        blockers.append(f"source_artifacts[{index}].kind must be one of {sorted(SOURCE_ARTIFACT_KINDS)}")
    _validate_repo_path(raw_path, f"source_artifacts[{index}].path", blockers)
    return kind, raw_path


def _load_source_artifacts(
    repo: Path,
    values: list[str],
    blockers: list[str],
    warnings: list[str],
    checks: list[dict[str, str]],
) -> list[dict[str, Any]]:
    if not values:
        blockers.append("moulinette plan needs at least one --source-artifact kind:path")
        checks.append(_check("moulinette_source_artifacts", "blocked", "missing"))
        return []

    artifacts: list[dict[str, Any]] = []
    for index, value in enumerate(values, start=1):
        kind, raw_path = _parse_source_artifact(value, index, blockers)
        if not kind or not raw_path:
            continue
        path = _artifact_path(repo, raw_path)
        payload: dict[str, Any] | None = None
        if not path.exists():
            blockers.append(f"missing source artifact file: {_display_path(repo, path)}")
            checks.append(_check("moulinette_source_artifact_file", "blocked", _display_path(repo, path)))
        else:
            try:
                loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
            except OSError as exc:
                blockers.append(f"cannot read source artifact file {_display_path(repo, path)}: {exc}")
            except yaml.YAMLError as exc:
                blockers.append(f"invalid source artifact YAML {_display_path(repo, path)}: {exc}")
            else:
                if not isinstance(loaded, dict):
                    blockers.append(f"source artifact {_display_path(repo, path)} must contain a mapping")
                else:
                    payload = loaded
                    checks.append(_check("moulinette_source_artifact_file", "passed", _display_path(repo, path)))

        if payload is not None and kind in SUPPORTED_KINDS:
            validation = validate_artifact(payload, kind)
            blockers.extend(validation["blockers"])
            warnings.extend(validation["warnings"])
            checks.extend(validation["checks"])
            ready_state = payload.get("ready_state")
            ready_status = _text(ready_state.get("status")) if isinstance(ready_state, dict) else ""
            if ready_status != "ready":
                blockers.append(f"source artifact {raw_path} must have ready_state.status ready")

        artifacts.append(
            {
                "kind": kind,
                "path": raw_path,
                "id": _text(payload.get("id")) if payload else None,
                "ready_state": (
                    _text(payload.get("ready_state", {}).get("status"))
                    if isinstance(payload, dict) and isinstance(payload.get("ready_state"), dict)
                    else None
                ),
            }
        )

    checks.append(_check("moulinette_source_artifacts", "passed" if artifacts else "blocked", str(len(artifacts))))
    return artifacts


def collect_moulinette_plan(args: Namespace) -> dict[str, Any]:
    status = collect_status(args.repo, args.base, args.repo_slug)
    repo = Path(status["repo"])
    facts = dict(status["facts"])
    warnings = list(status["warnings"])
    blockers = list(status["blockers"])
    checks: list[dict[str, str]] = list(status["checks"])

    source_artifacts = _load_source_artifacts(
        repo,
        _list(getattr(args, "source_artifacts", [])),
        blockers,
        warnings,
        checks,
    )

    objective = _text(getattr(args, "objective", None))
    fix_targets = _list(getattr(args, "fix_targets", []))
    if not objective and not fix_targets:
        blockers.append("moulinette plan needs --objective or at least one --fix-target")

    target_branch = _text(getattr(args, "target_branch", None))
    target_head_sha = _text(getattr(args, "target_head_sha", None))
    if not target_branch or not _safe_branch(target_branch):
        blockers.append("moulinette plan needs a safe --target-branch")
    if not HEX40_RE.fullmatch(target_head_sha):
        blockers.append("moulinette plan needs --target-head-sha as a 40-character lowercase hex SHA")

    allowed_paths = _list(getattr(args, "allowed_paths", []))
    if not allowed_paths:
        blockers.append("moulinette plan needs at least one --allowed-path")
    for index, path in enumerate(allowed_paths, start=1):
        _validate_repo_path(path, f"allowed_paths[{index}]", blockers)

    validations = _list(getattr(args, "validations", []))
    if not validations:
        blockers.append("moulinette plan needs at least one --validation")

    stop_conditions = _list(getattr(args, "stop_conditions", []))
    if not stop_conditions:
        blockers.append("moulinette plan needs at least one --stop-condition")

    shell_policy = _text(getattr(args, "shell_policy", None))
    if shell_policy not in SHELL_POLICIES:
        blockers.append(f"moulinette plan needs --shell-policy one of {sorted(SHELL_POLICIES)}")

    max_iterations = _positive_int(getattr(args, "max_iterations", None))
    max_parallelism = _positive_int(getattr(args, "max_parallelism", None))
    if max_iterations is None:
        blockers.append("moulinette plan needs positive --max-iterations")
    if max_parallelism is None:
        blockers.append("moulinette plan needs positive --max-parallelism")

    embranchements_strategy = _text(getattr(args, "embranchements_strategy", None))
    boussole_profile = _text(getattr(args, "boussole_profile", None))
    compagnon = _text(getattr(args, "compagnon", None))
    for label, value in (
        ("embranchements_strategy", embranchements_strategy),
        ("boussole_profile", boussole_profile),
        ("compagnon", compagnon),
    ):
        if not value or not _safe_alias(value):
            blockers.append(f"moulinette plan needs safe --{label.replace('_', '-')}")

    facts["moulinette_source_artifacts"] = str(len(source_artifacts))
    facts["moulinette_allowed_paths"] = str(len(allowed_paths))
    facts["moulinette_validation_commands"] = str(len(validations))
    facts["moulinette_stop_conditions"] = str(len(stop_conditions))
    facts["moulinette_max_iterations"] = str(max_iterations or "")
    facts["moulinette_max_parallelism"] = str(max_parallelism or "")

    plan = {
        "status": "blocked" if blockers else "ready",
        "objective": objective or None,
        "fix_targets": fix_targets,
        "source_artifacts": source_artifacts,
        "target": {
            "base_branch": _text(getattr(args, "base", None)) or "dev",
            "branch": target_branch or None,
            "head_sha": target_head_sha or None,
        },
        "scope": {
            "allowed_paths": allowed_paths,
            "validation": validations,
            "stop_conditions": stop_conditions,
            "shell_policy": shell_policy or None,
        },
        "limits": {
            "max_iterations": max_iterations,
            "max_parallelism": max_parallelism,
        },
        "profiles": {
            "embranchements_strategy": embranchements_strategy or None,
            "boussole_profile": boussole_profile or None,
            "compagnon": compagnon or None,
        },
        "policy": {
            "no_write": True,
            "local_runner_available": True,
            "auto_commit": False,
            "auto_push": False,
            "auto_merge": False,
            "release": False,
            "credentials": "not_accessed",
            "model_routes": "not_changed",
        },
    }

    return {
        "command": "moulinette plan",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "task": _text(getattr(args, "task", None)) or None,
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks + [_check("no_write_boundary", "passed", "moulinette plan emitted plan only")],
        "planned_actions": [
            "review moulinette_plan before running the local validation pass",
            "use moulinette run/status/pause/resume only for local run-state and validation",
            "keep auto-push, auto-merge, releases, credentials, and model routes out of Moulinette by default",
        ],
        "moulinette_plan": plan,
    }


def _artifact_file(repo: Path, args: Namespace, blockers: list[str]) -> Path | None:
    raw = _text(getattr(args, "artifact_file", None))
    if not raw:
        blockers.append("moulinette run needs --file")
        return None
    _validate_repo_path(raw, "file", blockers)
    if blockers:
        return None
    return _artifact_path(repo, raw)


def _run_id_arg(args: Namespace, blockers: list[str], *, fallback: str = "") -> str:
    run_id = _text(getattr(args, "run_id", None)) or fallback
    if not run_id or not _safe_run_id(run_id):
        blockers.append("moulinette command needs safe --run-id")
        return ""
    return run_id


def _validation_result(repo: Path, command: str, timeout_seconds: int) -> dict[str, Any]:
    result: dict[str, Any] = {
        "command": command,
        "status": "failed",
        "returncode": None,
        "stdout": "",
        "stderr": "",
    }
    try:
        argv = shlex.split(command)
    except ValueError as exc:
        result["stderr"] = f"invalid argv: {exc}"
        return result
    if not argv:
        result["stderr"] = "empty validation command"
        return result
    try:
        completed = subprocess.run(
            argv,
            cwd=repo,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout_seconds,
        )
    except FileNotFoundError as exc:
        result["stderr"] = str(exc)
        return result
    except subprocess.TimeoutExpired as exc:
        result.update(
            {
                "status": "timeout",
                "stdout": (exc.stdout or "")[:2000] if isinstance(exc.stdout, str) else "",
                "stderr": (exc.stderr or "")[:2000] if isinstance(exc.stderr, str) else "",
            }
        )
        return result
    result.update(
        {
            "status": "passed" if completed.returncode == 0 else "failed",
            "returncode": completed.returncode,
            "stdout": completed.stdout[:2000],
            "stderr": completed.stderr[:2000],
        }
    )
    return result


def _runtime_override(
    args: Namespace,
    name: str,
    fallback: object,
    *,
    exact: bool = False,
) -> str | None:
    value = getattr(args, name, None)
    selected = value if value is not None else fallback
    if exact:
        return selected if isinstance(selected, str) and selected else None
    return _text(selected) or None


def _runtime_gate_args(
    args: Namespace,
    artifact: dict[str, Any],
    gate: dict[str, Any],
) -> Namespace:
    profiles = artifact.get("profiles") if isinstance(artifact.get("profiles"), dict) else {}
    task = _text(gate.get("task")) or _text(artifact.get("task_id")) or _text(getattr(args, "task", None))
    boussole_profile = _text(gate.get("boussole_profile")) or _text(profiles.get("boussole_profile"))
    compagnon = _text(gate.get("compagnon")) or _text(profiles.get("compagnon"))
    return Namespace(
        repo=getattr(args, "repo", "."),
        base=getattr(args, "base", "dev"),
        repo_slug=getattr(args, "repo_slug", None),
        task=task or None,
        step=_text(gate.get("step")) or None,
        mode=_text(gate.get("mode")) or None,
        boussole_profile=boussole_profile or None,
        compagnon=compagnon or None,
        boussole_evidence_file=_runtime_override(
            args, "boussole_evidence_file", gate.get("boussole_evidence")
        ),
        boussole_evidence_sha256=_runtime_override(
            args,
            "boussole_evidence_sha256",
            gate.get("boussole_evidence_sha256"),
            exact=True,
        ),
        boussole_advisory_selection=_runtime_override(
            args,
            "boussole_advisory_selection",
            gate.get("boussole_advisory_selection"),
            exact=True,
        ),
        boussole_advisory_context_digest=_runtime_override(
            args,
            "boussole_advisory_context_digest",
            gate.get("boussole_advisory_context_digest"),
            exact=True,
        ),
        boussole_advisory_request_digest=_runtime_override(
            args,
            "boussole_advisory_request_digest",
            gate.get("boussole_advisory_request_digest"),
            exact=True,
        ),
        boussole_config_file=_text(gate.get("boussole_file")) or None,
        compagnonnage_config_file=_text(gate.get("compagnonnage_file")) or None,
        require_executor_available=bool(gate.get("require_executor_available")),
        json=True,
    )


def _collect_declared_runtime_gate(
    args: Namespace,
    artifact: dict[str, Any] | None,
    blockers: list[str],
    checks: list[dict[str, str]],
) -> dict[str, Any] | None:
    if not isinstance(artifact, dict):
        return None
    gate = artifact.get("runtime_gate")
    if gate is None:
        checks.append(_check("moulinette_runtime_gate", "passed", "not declared"))
        return None
    if not isinstance(gate, dict):
        blockers.append("moulinette runtime_gate must be an object")
        checks.append(_check("moulinette_runtime_gate", "blocked", "not object"))
        return None
    if gate.get("required") is not True:
        checks.append(_check("moulinette_runtime_gate", "passed", "declared but not required"))
        return None
    report = collect_runtime_gate_check(_runtime_gate_args(args, artifact, gate))
    gate_blockers = list(report.get("blockers", []))
    blockers.extend(f"runtime gate blocked: {blocker}" for blocker in gate_blockers)
    checks.append(
        _check(
            "moulinette_runtime_gate",
            "blocked" if gate_blockers else "passed",
            report.get("status", "unknown"),
        )
    )
    return report


def _collect_moulinette_run(args: Namespace) -> dict[str, Any]:
    status = collect_status(args.repo, args.base, args.repo_slug)
    repo = Path(status["repo"])
    facts = dict(status["facts"])
    warnings = list(status["warnings"])
    blockers = list(status["blockers"])
    checks: list[dict[str, str]] = list(status["checks"])

    artifact_path = _artifact_file(repo, args, blockers)
    artifact = (
        _load_committed_moulinette_artifact(repo, artifact_path, blockers, checks)
        if artifact_path
        else None
    )
    if artifact is not None:
        validation = validate_artifact(artifact, "moulinette")
        blockers.extend(validation["blockers"])
        warnings.extend(validation["warnings"])
        checks.extend(validation["checks"])

    run_id = _run_id_arg(args, blockers, fallback=_text(artifact.get("id")) if artifact else "")
    state_path = _state_path(repo, run_id) if run_id else None
    if state_path and state_path.exists():
        existing = _load_yaml_mapping(state_path, "moulinette run state", blockers) or {}
        if existing.get("paused"):
            blockers.append(f"moulinette run {run_id} is paused; resume it before running")

    runtime_gate_report = _collect_declared_runtime_gate(args, artifact, blockers, checks)

    allow_dirty = bool(getattr(args, "allow_dirty", False))
    if facts.get("worktree") == "dirty" and not allow_dirty:
        blockers.append("moulinette run needs a clean worktree unless --allow-dirty is passed")

    shell_policy = _text(artifact.get("shell_policy")) if artifact else ""
    if shell_policy != "argv_only_no_shell":
        blockers.append("moulinette run MVP requires shell_policy argv_only_no_shell")
    validations = _list(artifact.get("validation")) if artifact else []
    if not validations:
        blockers.append("moulinette run needs at least one validation command in the artifact")
    limits = artifact.get("limits") if isinstance(artifact, dict) else {}
    max_iterations = _positive_int(limits.get("max_iterations") if isinstance(limits, dict) else None)
    if max_iterations is None:
        blockers.append("moulinette run needs positive limits.max_iterations")

    timeout_seconds = _positive_int(getattr(args, "max_validation_seconds", None)) or 120
    validation_results: list[dict[str, Any]] = []
    run_status = "blocked" if blockers else "running"
    started_at = _utc_timestamp()
    if not blockers:
        for command in validations:
            result = _validation_result(repo, command, timeout_seconds)
            validation_results.append(result)
            if result["status"] != "passed":
                blockers.append(f"validation failed: {command}")
                break
        run_status = "passed" if not blockers else "failed"

    state = {
        "schema_version": "0.1",
        "kind": "moulinette_run",
        "id": run_id or None,
        "artifact_file": _display_path(repo, artifact_path) if artifact_path else None,
        "status": run_status,
        "paused": False,
        "started_at": started_at,
        "completed_at": _utc_timestamp(),
        "iterations_completed": 1 if validation_results else 0,
        "validations": validation_results,
        "policy": {
            "auto_commit": False,
            "auto_push": False,
            "auto_merge": False,
            "shell": "argv_only_no_shell",
        },
        "warnings": warnings,
        "blockers": blockers,
    }
    if runtime_gate_report is not None:
        state["runtime_gate"] = runtime_gate_report
    if state_path:
        _write_state(state_path, state)
        facts["moulinette_state_path"] = _display_path(repo, state_path)

    checks.append(_check("moulinette_run_state_write", "passed" if state_path else "blocked", run_id))
    checks.append(_check("moulinette_no_external_write", "passed", "no push, PR, merge, release, credential, or model-route action"))
    return {
        "command": "moulinette run",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "status": "blocked" if blockers and not validation_results else run_status,
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
        "moulinette_run": state,
        "runtime_gate": runtime_gate_report,
    }


def _collect_moulinette_status(args: Namespace) -> dict[str, Any]:
    status = collect_status(args.repo, args.base, args.repo_slug)
    repo = Path(status["repo"])
    facts = dict(status["facts"])
    blockers = list(status["blockers"])
    run_id = _run_id_arg(args, blockers)
    state_path = _state_path(repo, run_id) if run_id else None
    state = _load_yaml_mapping(state_path, "moulinette run state", blockers) if state_path else None
    if state_path:
        facts["moulinette_state_path"] = _display_path(repo, state_path)
    return {
        "command": "moulinette status",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "status": "blocked" if blockers else str(state.get("status") or "unknown"),
        "facts": facts,
        "warnings": list(status["warnings"]),
        "blockers": blockers,
        "checks": [_check("moulinette_state_read", "passed" if state else "blocked", run_id)],
        "moulinette_run": state or {},
    }


def _collect_moulinette_pause(args: Namespace) -> dict[str, Any]:
    status = collect_status(args.repo, args.base, args.repo_slug)
    repo = Path(status["repo"])
    facts = dict(status["facts"])
    blockers = list(status["blockers"])
    run_id = _run_id_arg(args, blockers)
    state_path = _state_path(repo, run_id) if run_id else None
    state = _load_yaml_mapping(state_path, "moulinette run state", blockers) if state_path else None
    reason = _text(getattr(args, "reason", None)) or "paused manually"
    if state is not None:
        state["previous_status"] = state.get("status")
        state["status"] = "paused"
        state["paused"] = True
        state["paused_at"] = _utc_timestamp()
        state["pause_reason"] = reason[:300]
        _write_state(state_path, state)
        facts["moulinette_state_path"] = _display_path(repo, state_path)
    return {
        "command": "moulinette pause",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "status": "blocked" if blockers else "paused",
        "facts": facts,
        "warnings": list(status["warnings"]),
        "blockers": blockers,
        "checks": [_check("moulinette_state_pause", "passed" if state else "blocked", run_id)],
        "moulinette_run": state or {},
    }


def _collect_moulinette_resume(args: Namespace) -> dict[str, Any]:
    status = collect_status(args.repo, args.base, args.repo_slug)
    repo = Path(status["repo"])
    facts = dict(status["facts"])
    blockers = list(status["blockers"])
    run_id = _run_id_arg(args, blockers)
    state_path = _state_path(repo, run_id) if run_id else None
    state = _load_yaml_mapping(state_path, "moulinette run state", blockers) if state_path else None
    if state is not None:
        if not state.get("paused"):
            blockers.append(f"moulinette run {run_id} is not paused")
        else:
            state["status"] = "resumed"
            state["paused"] = False
            state["resumed_at"] = _utc_timestamp()
            _write_state(state_path, state)
            facts["moulinette_state_path"] = _display_path(repo, state_path)
    return {
        "command": "moulinette resume",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "status": "blocked" if blockers else "resumed",
        "facts": facts,
        "warnings": list(status["warnings"]),
        "blockers": blockers,
        "checks": [_check("moulinette_state_resume", "passed" if state and not blockers else "blocked", run_id)],
        "moulinette_run": state or {},
    }


def moulinette_command(args: Namespace) -> int:
    command = getattr(args, "moulinette_command", None)
    if command == "plan":
        report = collect_moulinette_plan(args)
    elif command == "run":
        report = _collect_moulinette_run(args)
    elif command == "status":
        report = _collect_moulinette_status(args)
    elif command == "pause":
        report = _collect_moulinette_pause(args)
    elif command == "resume":
        report = _collect_moulinette_resume(args)
    else:
        report = {
            "command": "moulinette",
            "status": "blocked",
            "facts": {},
            "warnings": [],
            "blockers": ["moulinette needs a subcommand such as plan"],
            "checks": [],
        }
    emit_report(report, getattr(args, "json", False))
    return 1 if report["blockers"] else 0
