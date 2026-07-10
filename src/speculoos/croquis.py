"""No-write Croquis single-PR planning commands."""

from __future__ import annotations

from argparse import Namespace
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from .artifacts import validate_artifact
from .reporting import emit_report
from .status import collect_status


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _list(values: object) -> list[str]:
    if not isinstance(values, list):
        return []
    return [str(value).strip() for value in values if str(value).strip()]


def _safe_slug(value: str) -> str:
    slug = "".join(char.lower() if char.isalnum() else "-" for char in value.strip())
    while "--" in slug:
        slug = slug.replace("--", "-")
    return slug.strip("-")


def _default_artifact_id(task: str, objective: str) -> str:
    if task:
        return task
    objective_slug = _safe_slug(objective)[:64].strip("-")
    return objective_slug or "croquis-draft"


def _default_artifact_path(artifact_id: str) -> str:
    return f".speculoos/croquis/{artifact_id}.yaml"


def _validate_relative_path(value: str, label: str, blockers: list[str]) -> None:
    if not value:
        blockers.append(f"{label} is required")
        return
    path = PurePosixPath(value)
    if path.is_absolute() or value == ".." or value.startswith("../") or "/../" in value:
        blockers.append(f"{label} must stay inside the repository")


def _artifact_file(repo: Path, file_value: str, task: str) -> Path | None:
    if file_value:
        path = Path(file_value)
        return path if path.is_absolute() else repo / path
    if task:
        return repo / _default_artifact_path(task)
    return None


def build_croquis_draft(args: Namespace, repo: Path, blockers: list[str]) -> dict[str, Any]:
    objective = _text(getattr(args, "objective", None))
    task = _text(getattr(args, "task", None))
    artifact_id = _text(getattr(args, "artifact_id", None)) or _default_artifact_id(task, objective)
    artifact_path = _text(getattr(args, "artifact_path", None)) or _default_artifact_path(artifact_id)
    target_paths = _list(getattr(args, "target_paths", []))
    read_paths = _list(getattr(args, "read_paths", []))
    acceptance = _list(getattr(args, "acceptance", []))
    steps = _list(getattr(args, "implementation_steps", []))
    validations = _list(getattr(args, "validations", []))

    if not objective:
        blockers.append("croquis draft needs --objective")
    if not task:
        blockers.append("croquis draft needs --task")
    _validate_relative_path(artifact_path, "artifact_path", blockers)

    missing: list[str] = []
    for field, values in (
        ("target_paths", target_paths),
        ("acceptance_criteria", acceptance),
        ("implementation_steps", steps),
        ("validation", validations),
    ):
        if not values:
            missing.append(field)

    artifact = {
        "schema_version": "0.1",
        "kind": "croquis",
        "id": artifact_id,
        "task_id": task or artifact_id,
        "status": "draft",
        "orchestration": {
            "workflow_owner": "speculoos",
            "conversation_owner": _text(getattr(args, "conversation_owner", None)) or "openclaw",
            "agent_adapter": _text(getattr(args, "agent_adapter", None)) or "codex",
            "model_profile": _text(getattr(args, "model_profile", None)) or "boussole/implementation_handoff",
        },
        "objective": objective,
        "target_paths": target_paths,
        "read_paths": read_paths,
        "allowed_paths": _list(getattr(args, "allowed_paths", [])) or target_paths,
        "blocked_paths": _list(getattr(args, "blocked_paths", [])),
        "acceptance_criteria": acceptance,
        "implementation_steps": steps,
        "validation": validations,
        "risk_notes": _list(getattr(args, "risks", [])),
        "artifacts_to_create": [artifact_path],
        "ready_state": {
            "status": "blocked" if missing else "not_evaluated",
            "missing": missing,
        },
    }
    return artifact


def collect_croquis_draft(args: Namespace) -> dict[str, Any]:
    status = collect_status(args.repo, args.base, args.repo_slug)
    repo = Path(status["repo"])
    facts = dict(status["facts"])
    warnings = list(status["warnings"])
    blockers = list(status["blockers"])
    checks: list[dict[str, str]] = list(status["checks"])

    artifact = build_croquis_draft(args, repo, blockers)
    validation = validate_artifact(artifact, "croquis")
    warnings.extend(validation["warnings"])
    blockers.extend(validation["blockers"])
    checks.extend(validation["checks"])
    facts.update(validation["facts"])
    facts["artifact_path"] = artifact["artifacts_to_create"][0]
    facts["croquis_ready_state"] = str(artifact.get("ready_state", {}).get("status", "missing"))
    facts["croquis_target_paths"] = str(len(artifact.get("target_paths", [])))

    return {
        "command": "croquis draft",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "task": _text(getattr(args, "task", None)) or None,
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks + [_check("no_write_boundary", "passed", "draft command emitted artifact only")],
        "planned_actions": [
            f"review proposed Croquis artifact for {artifact['id']}",
            f"commit {artifact['artifacts_to_create'][0]} only in a later explicit artifact-writing slice",
        ],
        "artifact": artifact,
        "artifact_yaml": yaml.safe_dump(artifact, sort_keys=False),
    }


def collect_croquis_status(args: Namespace) -> dict[str, Any]:
    status = collect_status(args.repo, args.base, args.repo_slug)
    repo = Path(status["repo"])
    facts = dict(status["facts"])
    warnings = list(status["warnings"])
    blockers = list(status["blockers"])
    checks: list[dict[str, str]] = list(status["checks"])
    task = _text(getattr(args, "task", None))
    path = _artifact_file(repo, _text(getattr(args, "artifact_file", None)), task)
    facts["artifact_file"] = str(path.relative_to(repo)) if path and path.is_relative_to(repo) else (str(path) if path else "missing")

    artifact: dict[str, Any] | None = None
    if path is None:
        blockers.append("croquis status needs --file or --task")
        checks.append(_check("croquis_artifact_file", "blocked", "missing"))
    elif not path.exists():
        blockers.append(f"missing Croquis artifact file: {path}")
        checks.append(_check("croquis_artifact_file", "blocked", str(path)))
    else:
        try:
            payload = yaml.safe_load(path.read_text(encoding="utf-8"))
        except OSError as exc:
            blockers.append(f"cannot read Croquis artifact file {path}: {exc}")
            checks.append(_check("croquis_artifact_file", "blocked", str(exc)))
        except yaml.YAMLError as exc:
            blockers.append(f"invalid Croquis artifact YAML: {exc}")
            checks.append(_check("croquis_artifact_yaml", "blocked", str(exc)))
        else:
            if not isinstance(payload, dict):
                blockers.append("Croquis artifact YAML must contain a mapping")
                checks.append(_check("croquis_artifact_mapping", "blocked", "not mapping"))
            else:
                artifact = payload
                checks.append(_check("croquis_artifact_file", "passed", str(path)))

    if artifact is not None:
        validation = validate_artifact(artifact, "croquis")
        warnings.extend(validation["warnings"])
        blockers.extend(validation["blockers"])
        checks.extend(validation["checks"])
        facts.update(validation["facts"])
        ready_state = artifact.get("ready_state")
        if isinstance(ready_state, dict):
            facts["croquis_ready_state"] = _text(ready_state.get("status")) or "missing"
        facts["croquis_target_paths"] = str(len(artifact.get("target_paths", []))) if isinstance(artifact.get("target_paths"), list) else "missing"

    return {
        "command": "croquis status",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "task": task or None,
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks + [_check("read_only_boundary", "passed", "status command performed no writes")],
        "artifact": artifact,
    }


def croquis_command(args: Namespace) -> int:
    command = getattr(args, "croquis_command", None)
    if command == "draft":
        report = collect_croquis_draft(args)
    elif command == "status":
        report = collect_croquis_status(args)
    else:
        report = {
            "command": "croquis",
            "status": "blocked",
            "facts": {},
            "warnings": [],
            "blockers": ["croquis needs a subcommand such as draft or status"],
            "checks": [],
        }
    emit_report(report, getattr(args, "json", False))
    return 1 if report["blockers"] else 0
