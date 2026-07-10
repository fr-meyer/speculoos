"""No-write Moulinette automation-loop planning commands."""

from __future__ import annotations

import re
from argparse import Namespace
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from .artifacts import SUPPORTED_KINDS, validate_artifact
from .reporting import emit_report
from .status import collect_status

HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
SAFE_ALIAS_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/+-]*$")
SAFE_BRANCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]*$")
SOURCE_ARTIFACT_KINDS = {"fresque", "croquis", "feuilleton", "loupe"}
SHELL_POLICIES = {"argv_only_no_shell", "no_shell", "manual_only"}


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
            "run_not_implemented": True,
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
            "review moulinette_plan before any future runner exists",
            "implement run/status/pause/resume only after planner evidence is stable",
            "keep auto-push, auto-merge, releases, credentials, and model routes out of Moulinette by default",
        ],
        "moulinette_plan": plan,
    }


def moulinette_command(args: Namespace) -> int:
    command = getattr(args, "moulinette_command", None)
    if command == "plan":
        report = collect_moulinette_plan(args)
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
